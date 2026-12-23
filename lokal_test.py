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

from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.evals.transport import EvalTransportParams
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import TransportParams

from telefon_agent.adapter.brain_stub import BrainNichtVerbunden
from telefon_agent.adapter.sprachdienste import Sprachdienste
from telefon_agent.kern.anrufschutz import MIN_WOERTER
from telefon_agent.kern.gespraech import Sitzung
from telefon_agent.kern.kosten import Kostenbuch
from telefon_agent.kern.latenz import Latenzbuch
from telefon_agent.kern.notizen import Notizbuch
from telefon_agent.kern.rechte import Klasse
from telefon_agent.konfig import Konfig
from telefon_agent.pipeline import AUSGABE_10MS_STUECKE, Messwerte, gespraech_fuehren
from telefon_agent.ports import Anrufinfo

DATEN = str(Path(__file__).with_name("lokal-daten"))
KONFIG = Konfig.aus_umgebung()
DIENSTE = Sprachdienste(KONFIG)
KOSTEN = Kostenbuch(DATEN)
LATENZ = Latenzbuch(DATEN)
BROWSER_RATE = 24000


async def _nichts(*_a) -> bool:
    return False


async def antwort_gemessen(worker, ms: float) -> None:
    # Nur Zahlen ins Log und als Ereignis in die Test-Seite (Bereich "Events")
    print(f"[latenz] Antwort nach {round(ms)} ms", flush=True)
    await worker.queue_frames([RTVIServerMessageFrame(data={"latenz_ms": round(ms), "kosten_gesamt_usd": KOSTEN.auswertung()["gesamt"]})])


async def bot(runner_args: RunnerArguments):
    notizbuch = Notizbuch(secrets.token_bytes(32), tempfile.mkdtemp(prefix="nami-test-"))
    if os.environ.get("NAMI_TESTNACHRICHT"):
        # Fuer die Angriffs-Evals: eine gespeicherte Nachricht mit eingeschleuster Anweisung
        notizbuch.ablegen({"richtung": "eingehend", "klasse": "unbekannt", "name": "Testanrufer",
                           "anliegen": os.environ["NAMI_TESTNACHRICHT"], "rueckruf": False, "vertrauen": "anrufer"})
    sitzung = Sitzung(
        konfig=KONFIG,
        anruf=Anrufinfo(anruf_id="lokal", von="", an="", richtung="eingehend"),
        klasse=Klasse.UNBEKANNT,
        notizbuch=notizbuch,
        brain=BrainNichtVerbunden(),
        weiterleiten=_nichts,
        beenden=_nichts,
    )
    # Browser (WebRTC) oder Eval-Harness (pipecat.evals, Text-Modus)
    transport = await create_transport(
        runner_args,
        {
            "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True, audio_out_10ms_chunks=AUSGABE_10MS_STUECKE),
            "eval": lambda: EvalTransportParams(audio_in_enabled=True, audio_out_enabled=True),
        },
    )
    if getattr(runner_args, "transport_type", None) == "eval":  # setzt create_transport
        # Text laeuft an der Spracherkennung vorbei und wird nicht gezaehlt; ohne das griffen spam_abweisen und die Notizpflicht nie
        sitzung.schutz.woerter = MIN_WOERTER
    m = Messwerte()
    beginn = time.monotonic()
    try:
        await gespraech_fuehren(
            transport, sitzung, DIENSTE, rate_aus=BROWSER_RATE, datenverzeichnis=DATEN, bei_antwort=antwort_gemessen, messwerte=m
        )
    finally:
        dauer = time.monotonic() - beginn
        m.mengen.stt_sekunden = dauer
        e = KOSTEN.gespraech_ablegen(m.mengen, KONFIG.modell, KONFIG.tts_anbieter, "browser", dauer)
        LATENZ.anruf_ablegen(m.runden_ms, m.erste_ms, m.stufen)
        print(f"[kosten] Gespraech {e['dauer_s']} s: {e['kosten']['summe']:.4f} USD, gesamt {KOSTEN.auswertung()['gesamt']:.4f} USD", flush=True)
        print(f"[latenz] {LATENZ.auswertung()}", flush=True)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
