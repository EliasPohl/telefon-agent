"""Baut und startet die Pipecat-Pipeline fuer einen einzelnen Anruf.

Telefon (WebSocket) -> Erkennung -> Claude Haiku (+ Werkzeuge) -> Stimme -> Telefon.
Unterbrechen (Barge-in) ist an: spricht der Anrufer, bricht die Ausgabe ab.
Es werden keine Gespraechsinhalte geloggt.
"""

from __future__ import annotations

import time

from fastapi import WebSocket

from .kern.gespraech import Sitzung, begruessung, systemanweisung, werkzeuge
from .kern.kosten import Mengen
from .ports import Sprachdienste

# Pausen nach dem Bericht: kurze Pause 150-400 ms bevor das Ende der Aeusserung gilt.
VAD_STOP_SEKUNDEN = 0.3
MAX_GESPRAECH_SEKUNDEN = 600
# Puffer fuer die Ausgabe in 10-ms-Stuecken (Standard 4); groesser glaettet Aussetzer bei CPU-Spitzen
AUSGABE_10MS_STUECKE = 8


def mengen_beobachter(mengen: Mengen):
    """Zaehlt Tokens und TTS-Zeichen aus den Pipecat-Metriken (nur Zahlen)."""
    from pipecat.frames.frames import MetricsFrame
    from pipecat.metrics.metrics import LLMUsageMetricsData, TTSUsageMetricsData
    from pipecat.observers.base_observer import BaseObserver

    class Mengenbeobachter(BaseObserver):
        async def on_push_frame(self, data):
            if not isinstance(data.frame, MetricsFrame):
                return
            for d in data.frame.data:
                if isinstance(d, LLMUsageMetricsData):
                    mengen.eingabe_tokens += d.value.prompt_tokens
                    mengen.ausgabe_tokens += d.value.completion_tokens
                    mengen.cache_lesen_tokens += d.value.cache_read_input_tokens or 0
                    mengen.cache_schreiben_tokens += d.value.cache_creation_input_tokens or 0
                elif isinstance(d, TTSUsageMetricsData):
                    mengen.tts_zeichen += d.value

    return Mengenbeobachter(observe_every_push=False)


async def anruf_fuehren(websocket: WebSocket, sitzung: Sitzung, dienste: Sprachdienste, latenzbuch=None, kostenbuch=None) -> str:
    """Fuehrt das Gespraech bis zum Ende. Gibt die Twilio-CallSid zurueck."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.frames.frames import EndFrame, LLMRunFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )
    from pipecat.runner.utils import parse_telephony_websocket
    from pipecat.serializers.twilio import TwilioFrameSerializer
    from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
    from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
    from pipecat.workers.runner import WorkerRunner

    art, daten = await parse_telephony_websocket(websocket)
    if art != "twilio":
        await websocket.close()
        return ""
    call_sid = daten["call_id"]
    sitzung.call_sid = call_sid

    k = sitzung.konfig
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            session_timeout=MAX_GESPRAECH_SEKUNDEN,
            audio_out_10ms_chunks=AUSGABE_10MS_STUECKE,
            # Legt am Ende ueber die Twilio-API auf; Zugangsdaten aus der Konfig, nicht aus os.environ
            serializer=TwilioFrameSerializer(
                stream_sid=daten["stream_id"],
                call_sid=call_sid,
                account_sid=k.twilio_account_sid,
                auth_token=k.twilio_auth_token,
            ),
        ),
    )

    stt = dienste.stt()
    llm = dienste.llm(systemanweisung(sitzung))
    tts = dienste.tts()

    kontext = LLMContext(tools=werkzeuge(sitzung))
    nutzer, assistent = LLMContextAggregatorPair(
        kontext,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SEKUNDEN)),
        ),
    )

    pipeline = Pipeline([transport.input(), stt, nutzer, llm, tts, transport.output(), assistent])
    # S1: Antwortzeit messen. Nur Zahlen, nie Inhalte.
    messung = UserBotLatencyObserver()
    runden_ms: list[float] = []
    erste: dict[str, float] = {}

    @messung.event_handler("on_latency_measured")
    async def gemessen(_obs, sekunden):
        runden_ms.append(float(sekunden) * 1000)

    @messung.event_handler("on_first_bot_speech_latency")
    async def erste_antwort(_obs, sekunden):
        erste["ms"] = round(float(sekunden) * 1000)

    mengen = Mengen()
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        processor_unusable_policy=ProcessorUnusablePolicy.END,
        observers=[messung, mengen_beobachter(mengen)],
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    async def beenden() -> None:
        await worker.queue_frames([EndFrame()])

    sitzung.beenden = beenden

    @transport.event_handler("on_client_connected")
    async def verbunden(_transport, _client):
        kontext.add_message({"role": "developer", "content": begruessung(sitzung)})
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def getrennt(_transport, _client):
        await runner.cancel()

    beginn = time.monotonic()
    try:
        await runner.run()
    finally:
        if kostenbuch is not None:
            dauer = time.monotonic() - beginn
            mengen.stt_sekunden = dauer  # Deepgram-Streaming rechnet die ganze Gespraechsdauer ab
            kostenbuch.gespraech_ablegen(mengen, k.modell, k.tts_anbieter, "twilio", dauer)
        if latenzbuch is not None:
            latenzbuch.anruf_ablegen(runden_ms, erste.get("ms"))
    return call_sid
