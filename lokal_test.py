"""Lokaler Test ohne Telefonnetz: Nami im Browser (http://localhost:7860/client).

Gleicher Aufbau wie pipeline.py (Systemanweisung, KI-Hinweis, Haiku, Deepgram, Silero),
aber SmallWebRTC statt Twilio. Ohne Brain-Werkzeuge, keine Anrufe nach aussen.
Start:  .venv\\Scripts\\python.exe lokal_test.py
"""

import os
import secrets
import time
import tempfile
from pathlib import Path

# Stimme fuer den Test; Vergleich mit: set LOKAL_TTS=pocket
os.environ["TTS_ANBIETER"] = os.environ.get("LOKAL_TTS", "deepgram")
# .env lokal laden, Werte werden nie ausgegeben
for zeile in Path(__file__).with_name(".env").read_text(encoding="utf-8").splitlines():
    if "=" in zeile and not zeile.lstrip().startswith("#"):
        name, wert = zeile.split("=", 1)
        os.environ.setdefault(name.strip(), wert.strip())
if os.environ["TTS_ANBIETER"] == "deepgram":
    os.environ.setdefault("TTS_STIMME", "aura-2-viktoria-de")

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.runner.types import RunnerArguments
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from telefon_agent.adapter.brain_stub import BrainNichtVerbunden
from telefon_agent.adapter.sprachdienste import Sprachdienste
from telefon_agent.kern.gespraech import Sitzung, begruessung, systemanweisung
from telefon_agent.kern.kosten import Kostenbuch, Mengen
from telefon_agent.kern.notizen import Notizbuch
from telefon_agent.kern.rechte import Klasse
from telefon_agent.konfig import Konfig
from telefon_agent.pipeline import AUSGABE_10MS_STUECKE, VAD_STOP_SEKUNDEN, mengen_beobachter
from telefon_agent.ports import Anrufinfo

KONFIG = Konfig.aus_umgebung()
DIENSTE = Sprachdienste(KONFIG)
KOSTEN = Kostenbuch(str(Path(__file__).with_name("lokal-daten")))


async def _nichts(*_a) -> bool:
    return False


async def bot(runner_args: RunnerArguments):
    sitzung = Sitzung(
        konfig=KONFIG,
        anruf=Anrufinfo(anruf_id="lokal", von="", an="", richtung="eingehend"),
        klasse=Klasse.UNBEKANNT,
        notizbuch=Notizbuch(secrets.token_bytes(32), tempfile.mkdtemp(prefix="nami-test-")),
        brain=BrainNichtVerbunden(),
        weiterleiten=_nichts,
        beenden=_nichts,
    )
    transport = SmallWebRTCTransport(
        webrtc_connection=runner_args.webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True, audio_out_10ms_chunks=AUSGABE_10MS_STUECKE),
    )
    kontext = LLMContext()  # shortcut: ohne Werkzeuge, im echten Anruf kommen sie aus werkzeuge(sitzung)
    nutzer, assistent = LLMContextAggregatorPair(
        kontext,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SEKUNDEN))),
    )
    pipeline = Pipeline(
        [transport.input(), DIENSTE.stt(), nutzer, DIENSTE.llm(systemanweisung(sitzung)), DIENSTE.tts(), transport.output(), assistent]
    )
    mengen = Mengen()
    messung = UserBotLatencyObserver()

    @messung.event_handler("on_latency_measured")
    async def gemessen(_obs, sekunden):
        # Nur Zahlen ins Log und als Ereignis in die Test-Seite
        print(f"[latenz] Antwort nach {round(sekunden * 1000)} ms", flush=True)
        stand = KOSTEN.auswertung()
        await worker.queue_frames([RTVIServerMessageFrame(data={"latenz_ms": round(sekunden * 1000), "kosten_gesamt_usd": stand["gesamt"]})])

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[messung, mengen_beobachter(mengen)],
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def verbunden(_t, _c):
        kontext.add_message({"role": "developer", "content": begruessung(sitzung)})
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def getrennt(_t, _c):
        await runner.cancel()

    beginn = time.monotonic()
    try:
        await runner.run()
    finally:
        dauer = time.monotonic() - beginn
        mengen.stt_sekunden = dauer
        e = KOSTEN.gespraech_ablegen(mengen, KONFIG.modell, KONFIG.tts_anbieter, "browser", dauer)
        print(f"[kosten] Gespraech {e['dauer_s']} s: {e['kosten']['summe']:.4f} USD, gesamt {KOSTEN.auswertung()['gesamt']:.4f} USD", flush=True)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
