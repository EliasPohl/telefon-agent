"""Baut und startet die Pipecat-Pipeline fuer ein Gespraech (Telefon oder lokaler Browser-Test).

Telefon (WebSocket) -> Erkennung -> Claude Haiku (+ Werkzeuge) -> Stimme -> Telefon.
Unterbrechen (Barge-in) ist an, kurze Einwuerfe ("mhm", "ja") unterbrechen aber nicht.
Es werden keine Gespraechsinhalte geloggt, nur Zahlen.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from fastapi import WebSocket
from loguru import logger

from .kern.anrufschutz import ABSCHIED, NACHFRAGE_STILLE, NORMAL, SPAM_ARTEN, STILLE_SEKUNDEN
from .kern.gespraech import (
    PIN_ANTWORT,
    Sitzung,
    abschlussnotiz,
    anliegen_offen,
    ansage,
    begruessung,
    pin_taste,
    systemanweisung,
    systemhinweis,
    werkzeuge,
)
from .kern.rechte import Klasse
from .kern.schutz import ERSATZ, ausgabe_pruefen, saetze_abtrennen
from .kern.kosten import Mengen
from .ports import Sprachdienste

# Empfehlung von Pipecat fuer Smart Turn v3: VAD stop_secs 0,2. Das Sprecherende entscheiden nur VAD + Smart Turn.
VAD_STOP_SEKUNDEN = 0.2
MAX_GESPRAECH_SEKUNDEN = 600
AUFLEGEN_SPAETESTENS = 25  # s nach dem Abschied, falls der Ton oder das Modell haengt
RETTEN_NACHLAUF, RETTEN_SATZENDE, RETTEN_MODELL = 0.7, 6, 8  # s: auf letzte Woerter, Satzende und die Notiz des Modells warten
RETTEN_HINWEIS = (
    "Das Gespraech ist zu Ende, der Anrufer hoert dich nicht mehr. Ruf jetzt einmal nachricht_hinterlassen auf und halte "
    "fest, was er bisher gesagt hat. Erfinde nichts; fehlt der Name, nimm 'unbekannt'."
)
# Ausgabe in 20-ms-Rahmen (Telefon-Codec-Rahmen; auch WebRTC sendet 20 ms)
AUSGABE_10MS_STUECKE = 2
# Waehrend Nami spricht, unterbricht der Anrufer erst ab so vielen Woertern (gegen "mhm", "ja", "okay")
RUECKKANAL_MIN_WOERTER = 3
# So lange nach der letzten Taste gilt die Eingabe auch ohne Raute (vergessen oder im Funk verloren)
PIN_ENDE_SEKUNDEN = 4.0
PIN_MIN_ZIFFERN = 4
# Telefon: Eingang 16 kHz fuer VAD/Smart Turn/STT, Ausgabe direkt 8 kHz (nur noch mu-law, kein zweites Resampling)
TELEFON_RATE_EIN = 16000
TELEFON_RATE_AUS = 8000


@dataclass
class Messwerte:
    """Nur Zahlen je Gespraech: Mengen fuer die Kosten, Antwortzeiten gesamt und je Stufe."""

    mengen: Mengen = field(default_factory=Mengen)
    runden_ms: list[float] = field(default_factory=list)
    erste_ms: float | None = None
    stufen: dict[str, list[float]] = field(default_factory=lambda: {"stt": [], "llm": [], "tts": []})


def stufe_aus_prozessor(name: str) -> str | None:
    """Ordnet eine TTFB-Messung ihrer Stufe zu (Name wie "DeepgramSTTService#0")."""
    for stufe in ("STT", "LLM", "TTS"):
        if stufe in name:
            return stufe.lower()
    return None


def ausgabe_filter(sitzung: Sitzung):
    """Prueft jeden Satz von Claude, bevor ihn die Stimme spricht (siehe kern/schutz.py). Loggt nur den Grund.

    Geprueft durchgelassener Text geht als dieselben Frames weiter (ein TTS-Kontext je Antwort, keine
    doppelten RTVI-Meldungen). Nach einem gesperrten Satz verstummt der Rest der Antwort.
    shortcut: RTVI-Clients (Browser-Test) sehen den Rohtext des LLM; am Telefon gibt es keinen solchen Client."""
    import re

    from pipecat.frames.frames import (
        InterruptionFrame,
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        LLMTextFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class Ausgabefilter(FrameProcessor):
        def __init__(self):
            super().__init__()
            self._leeren()

        def _leeren(self):
            self.frames: list = []  # gehaltene Original-Frames
            self.text = ""  # ihr Text, aneinandergehaengt (seit Antwortbeginn)
            self.ok = 0  # bis hier geprueft und unbedenklich
            self.gesendet = 0  # bis hier weitergegeben
            self.gesperrt = False

        def _schlecht(self, satz: str) -> bool:
            grund = ausgabe_pruefen(
                satz,
                systemprompt=systemanweisung(sitzung),
                kanarie=sitzung.kanarie,
                eigentuemer=sitzung.klasse is Klasse.EIGENTUEMER,
            )
            if grund:
                logger.warning(f"Ausgabefilter hat einen Satz ersetzt: {grund}")
            return bool(grund)

        async def _pruefen(self, direction, ende: bool = False) -> None:
            rest, start, schlecht_ab = self.text[self.ok :], 0, None
            grenzen = [m for m in re.finditer(r"(?<=[.!?\n])\s+", rest)]
            if ende:
                grenzen.append(re.search(r"$", rest))
            for m in grenzen:
                if rest[start : m.start()].strip() and self._schlecht(rest[start : m.start()]):
                    schlecht_ab = self.ok + start
                    break
                start = m.end()
            if schlecht_ab is not None:
                await self.push_frame(LLMTextFrame(self.text[self.gesendet : schlecht_ab] + ERSATZ + " "), direction)
                self.frames.clear()
                self.gesperrt = True
                return
            self.ok += start
            while self.frames and self.gesendet + len(self.frames[0].text) <= self.ok:
                f = self.frames.pop(0)
                self.gesendet += len(f.text)
                await self.push_frame(f, direction)

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
                if not self.gesperrt and not sitzung.legt_auf:
                    self.frames.append(frame)
                    self.text += frame.text
                    await self._pruefen(direction)
                return
            if isinstance(frame, (InterruptionFrame, LLMFullResponseStartFrame)):
                self._leeren()
            elif isinstance(frame, LLMFullResponseEndFrame):
                if not self.gesperrt:
                    await self._pruefen(direction, ende=True)
                self._leeren()
            await self.push_frame(frame, direction)

    return Ausgabefilter()


def mess_beobachter(m: Messwerte):
    """Zaehlt Tokens, TTS-Zeichen und die Zeit bis zum ersten Ergebnis je Stufe (TTFB)."""
    from pipecat.frames.frames import MetricsFrame
    from pipecat.metrics.metrics import LLMUsageMetricsData, TTFBMetricsData, TTSUsageMetricsData
    from pipecat.observers.base_observer import BaseObserver

    class Messbeobachter(BaseObserver):
        async def on_push_frame(self, data):
            if not isinstance(data.frame, MetricsFrame):
                return
            for d in data.frame.data:
                if isinstance(d, LLMUsageMetricsData):
                    m.mengen.eingabe_tokens += d.value.prompt_tokens
                    m.mengen.ausgabe_tokens += d.value.completion_tokens
                    m.mengen.cache_lesen_tokens += d.value.cache_read_input_tokens or 0
                    m.mengen.cache_schreiben_tokens += d.value.cache_creation_input_tokens or 0
                elif isinstance(d, TTSUsageMetricsData):
                    m.mengen.tts_zeichen += d.value
                elif isinstance(d, TTFBMetricsData) and d.value > 0:
                    stufe = stufe_aus_prozessor(d.processor)
                    if stufe:
                        m.stufen[stufe].append(d.value * 1000)

    return Messbeobachter(observe_every_push=False)


def pin_prozessor(sitzung: Sitzung, ergebnis_melden, toene: bool = False):
    """Faengt Telefontasten ab, bevor sie irgendwohin gelangen. Die PIN geht nie durch STT oder LLM.

    ``toene``: Tasten zusaetzlich am Klang erkennen (Handy-Gateway) und die Toene stummschalten."""
    import dataclasses

    from pipecat.frames.frames import InputAudioRawFrame, InputDTMFFrame
    from pipecat.processors.frame_processor import FrameProcessor

    from .kern.tasten import Tastenerkennung

    class PinPruefer(FrameProcessor):
        def __init__(self):
            super().__init__()
            self.toene = toene
            self.gemeldet = False
            self.letzte_taste = 0.0
            self.erkennung: Tastenerkennung | None = None

        async def _taste(self, taste: str) -> None:
            if not self.gemeldet:
                self.gemeldet = True
                logger.warning(f"Erste Telefontaste erkannt ({'am Ton' if self.toene else 'als Ereignis'})")  # nie welche
            self.letzte_taste = time.monotonic()
            ergebnis = pin_taste(sitzung, taste)
            if ergebnis:
                logger.warning(f"PIN-Eingabe: {ergebnis}")
                await ergebnis_melden(ergebnis)

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, InputDTMFFrame):
                self.toene = False  # Tasten kommen als Ereignis; am Klang wuerden sie doppelt zaehlen
                await self._taste(frame.button.value)
                return  # Tasten nicht weiterreichen
            if isinstance(frame, InputAudioRawFrame) and sitzung.pin_puffer and time.monotonic() - self.letzte_taste > PIN_ENDE_SEKUNDEN:
                await self._taste("#" if len(sitzung.pin_puffer) >= PIN_MIN_ZIFFERN else "*")  # zu kurz: verwerfen
            if self.toene and isinstance(frame, InputAudioRawFrame) and frame.num_channels == 1:
                if self.erkennung is None or self.erkennung.rate != frame.sample_rate:
                    self.erkennung = Tastenerkennung(frame.sample_rate)
                tasten, ton = self.erkennung.verarbeiten(frame.audio)
                for taste in tasten:
                    await self._taste(taste)
                if ton != frame.audio:
                    frame = dataclasses.replace(frame, audio=ton)
            await self.push_frame(frame, direction)

    return PinPruefer()


async def gespraech_fuehren(
    transport,
    sitzung: Sitzung,
    dienste: Sprachdienste,
    *,
    rate_ein: int | None = None,
    rate_aus: int | None = None,
    datenverzeichnis: str = "",
    bei_antwort=None,
    messwerte: Messwerte | None = None,
    bei_start=None,
) -> Messwerte:
    """Gemeinsamer Ablauf fuer Telefon und Browser. Gibt die Messwerte des Gespraechs zurueck."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.frames.frames import EndFrame, LLMRunFrame, SpeechOutputAudioRawFrame, TTSSpeakFrame
    from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )
    from pipecat.turns.user_start.min_words_user_turn_start_strategy import MinWordsUserTurnStartStrategy
    from pipecat.turns.user_turn_strategies import UserTurnStrategies
    from pipecat.workers.runner import WorkerRunner

    m = messwerte or Messwerte()
    kontext = LLMContext(tools=werkzeuge(sitzung))
    nutzer, assistent = LLMContextAggregatorPair(
        kontext,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=VAD_STOP_SEKUNDEN)),
            # Stopp bleibt Standard (Smart Turn v3); Start braucht waehrend Nami spricht mehrere Woerter
            user_turn_strategies=UserTurnStrategies(start=[MinWordsUserTurnStartStrategy(min_words=RUECKKANAL_MIN_WOERTER)]),
            user_idle_timeout=STILLE_SEKUNDEN,
        ),
    )

    worker: PipelineWorker

    async def pin_ergebnis(ergebnis: str) -> None:
        from pipecat.frames.frames import LLMUpdateSettingsFrame
        from pipecat.services.settings import LLMSettings

        # Systemprompt neu, damit er zur Klasse passt (sonst steht dort weiter "unbekannter Anrufer")
        neu = LLMUpdateSettingsFrame(delta=LLMSettings(system_instruction=systemanweisung(sitzung)))
        await worker.queue_frames([neu, TTSSpeakFrame(PIN_ANTWORT[ergebnis], append_to_context=True)])

    pipeline = Pipeline(
        [
            transport.input(),
            pin_prozessor(sitzung, pin_ergebnis, toene=sitzung.konfig.sip_modus == "server"),
            dienste.stt(),
            nutzer,
            dienste.llm(systemanweisung(sitzung)),
            ausgabe_filter(sitzung),
            dienste.tts(),
            transport.output(),
            assistent,
        ]
    )

    messung = UserBotLatencyObserver()

    @messung.event_handler("on_latency_measured")
    async def gemessen(_obs, sekunden):
        m.runden_ms.append(float(sekunden) * 1000)
        if bei_antwort:
            await bei_antwort(worker, float(sekunden) * 1000)

    @messung.event_handler("on_first_bot_speech_latency")
    async def erste_antwort(_obs, sekunden):
        m.erste_ms = round(float(sekunden) * 1000)

    raten = {k: v for k, v in (("audio_in_sample_rate", rate_ein), ("audio_out_sample_rate", rate_aus)) if v}
    params = PipelineParams(enable_metrics=True, enable_usage_metrics=True, **raten)
    worker = PipelineWorker(
        pipeline,
        params=params,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
        observers=[messung, mess_beobachter(m)],
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    async def beenden() -> None:
        await worker.queue_frames([EndFrame()])

    sitzung.beenden = beenden
    abschied_laeuft: list[asyncio.Task] = []

    async def auflegen(art: str, zusammenfassung: str = "") -> None:
        """Notiz, fester Abschied, dann Schluss. Ein Dazwischenreden haelt das nicht auf."""
        if sitzung.legt_auf:
            return
        sitzung.legt_auf = True

        async def notbremse() -> None:
            await asyncio.sleep(AUFLEGEN_SPAETESTENS)
            await runner.cancel()

        abschied_laeuft.append(asyncio.create_task(notbremse()))
        logger.info(f"Gespraech beendet: {art}")
        abschied = TTSSpeakFrame(ABSCHIED[art])
        abschied.interruptible = False
        if art in SPAM_ARTEN:
            abschlussnotiz(sitzung, art, zusammenfassung)
        await worker.queue_frames([abschied])
        if art not in SPAM_ARTEN:
            await anliegen_retten()
            abschlussnotiz(sitzung, art, NICHT_NOTIERT if anliegen_offen(sitzung) else "")
        await beenden()

    rettung = asyncio.Lock()
    redet = False

    async def anliegen_retten() -> None:
        """Hat der Anrufer etwas gesagt, aber Nami noch nichts notiert, holt das Modell das stumm nach."""
        async with rettung:  # Auflegen und Verbindungsende koennen zusammenfallen
            if sitzung.nachrichten_anzahl:
                return
            await asyncio.sleep(RETTEN_NACHLAUF)  # die Erkennung liefert die letzten Woerter etwas spaeter
            ende = time.monotonic() + RETTEN_SATZENDE
            while redet and time.monotonic() < ende:
                await asyncio.sleep(0.05)
            if not anliegen_offen(sitzung):
                return
            sitzung.legt_auf = True
            kontext.add_message({"role": "developer", "content": systemhinweis(sitzung, RETTEN_HINWEIS)})
            await worker.queue_frames([LLMRunFrame()])
            ende = time.monotonic() + RETTEN_MODELL
            while anliegen_offen(sitzung) and time.monotonic() < ende:
                await asyncio.sleep(0.05)

    NICHT_NOTIERT = "Der Anrufer hat etwas gesagt, die Nachricht konnte aber nicht notiert werden."

    async def anrufer_weg() -> None:
        await anliegen_retten()
        if anliegen_offen(sitzung):
            abschlussnotiz(sitzung, NORMAL, NICHT_NOTIERT)
        await runner.cancel()

    sitzung.auflegen = auflegen
    sitzung.anrufer_weg = anrufer_weg
    schutz = sitzung.schutz

    async def zum_schluss_kommen(grund: str) -> None:
        text = f"{grund} Komm jetzt zum Schluss: notiere das Anliegen mit nachricht_hinterlassen, verabschiede dich und leg auf."
        kontext.add_message({"role": "developer", "content": systemhinweis(sitzung, text)})

    @nutzer.event_handler("on_user_turn_started")
    async def faengt_an(_agg, _strategie):
        nonlocal redet
        redet = True

    @nutzer.event_handler("on_user_turn_stopped")
    async def gesagt(_agg, _strategie, nachricht):
        nonlocal redet
        redet = False
        ergebnis = schutz.aeusserung(nachricht.content or "")
        if sitzung.klasse is not Klasse.UNBEKANNT:
            return
        if ergebnis == "ende":
            await auflegen("hinhalten", "Der Anrufer hat mehrfach fast woertlich dasselbe gesagt.")
        elif ergebnis == "hinweis":
            await zum_schluss_kommen("Der Anrufer wiederholt sich.")

    @nutzer.event_handler("on_user_turn_idle")
    async def stille(_agg):
        if schutz.pause() == "nachfragen":
            await worker.queue_frames([TTSSpeakFrame(NACHFRAGE_STILLE)])
            return
        await auflegen("stille")

    if bei_start:
        # SIP: erst annehmen bzw. waehlen, wenn die Pipeline laeuft, sonst geht die Begruessung verloren
        @worker.event_handler("on_pipeline_started")
        async def gestartet(_worker, _frame):
            try:
                await bei_start()
            except Exception as fehler:
                logger.warning(f"Anruf nicht zustande gekommen: {type(fehler).__name__}")
                await beenden()

    @transport.event_handler("on_client_connected")
    async def verbunden(_transport, _client):
        text = ansage(sitzung)
        if text is None:
            kontext.add_message({"role": "developer", "content": systemhinweis(sitzung, begruessung(sitzung))})
            await worker.queue_frames([LLMRunFrame()])
            return
        # Feste Begruessung ohne LLM-Runde; als Audio aus dem Cache, sonst direkt ueber die TTS.
        # SpeechOutput: sonst merkt die Stille-Erkennung nicht, dass Nami gesprochen hat
        kontext.add_message({"role": "assistant", "content": text})
        rate = rate_aus or 24000
        audio = await dienste.ansage_audio(text, rate, datenverzeichnis) if datenverzeichnis else None
        if audio:
            await worker.queue_frames([SpeechOutputAudioRawFrame(audio=audio, sample_rate=rate, num_channels=1)])
        else:
            await worker.queue_frames([TTSSpeakFrame(text, append_to_context=False)])

    @transport.event_handler("on_client_disconnected")
    async def getrennt(_transport, _client):
        await anrufer_weg()

    async def waechter() -> None:
        # Unbekannte duerfen das Gespraech nicht beliebig ausdehnen; nach gueltiger PIN gilt das nicht mehr
        beginn, notiert = time.monotonic(), 0
        while sitzung.klasse is Klasse.UNBEKANNT:
            await asyncio.sleep(1)
            sekunden = time.monotonic() - beginn
            if sitzung.nachrichten_anzahl > notiert:
                notiert, schutz.nachricht_nach = sitzung.nachrichten_anzahl, sekunden
            stand = schutz.zeit(sekunden)
            if stand == "hinweis":
                await zum_schluss_kommen("Das Gespraech dauert schon lange.")
            elif stand == "ende" and sitzung.klasse is Klasse.UNBEKANNT:
                await auflegen("zeitlimit")
                return

    aufpasser = asyncio.create_task(waechter())
    try:
        await runner.run()
    finally:
        for aufgabe in (aufpasser, *abschied_laeuft):
            aufgabe.cancel()
    return m


async def anruf_fuehren(websocket: WebSocket, sitzung: Sitzung, dienste: Sprachdienste, latenzbuch=None, kostenbuch=None) -> str:
    """Fuehrt ein Telefongespraech bis zum Ende. Gibt die Twilio-CallSid zurueck."""
    from pipecat.runner.utils import parse_telephony_websocket
    from pipecat.serializers.twilio import TwilioFrameSerializer
    from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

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

    beginn = time.monotonic()
    m = Messwerte()
    try:
        await gespraech_fuehren(
            transport,
            sitzung,
            dienste,
            rate_ein=TELEFON_RATE_EIN,
            rate_aus=TELEFON_RATE_AUS,
            datenverzeichnis=k.datenverzeichnis,
            messwerte=m,
        )
    finally:
        dauer = time.monotonic() - beginn
        if kostenbuch is not None:
            m.mengen.stt_sekunden = dauer  # Deepgram-Streaming rechnet die ganze Gespraechsdauer ab
            kostenbuch.gespraech_ablegen(m.mengen, k.modell, k.tts_anbieter, "twilio", dauer, fremd=sitzung.klasse is Klasse.UNBEKANNT)
        if latenzbuch is not None:
            latenzbuch.anruf_ablegen(m.runden_ms, m.erste_ms, m.stufen)
    return call_sid


async def sip_anruf_fuehren(transport, sitzung: Sitzung, dienste: Sprachdienste, start, latenzbuch=None, kostenbuch=None) -> None:
    """Fuehrt ein SIP-Gespraech bis zum Ende. ``start`` nimmt an bzw. waehlt, sobald die Pipeline laeuft."""
    import asyncio

    k = sitzung.konfig

    async def ende(*_args) -> None:
        await (sitzung.anrufer_weg or sitzung.beenden)()

    # Nicht zustande gekommen (besetzt, aufgelegt beim Klingeln): sonst liefe die Pipeline ewig
    for ereignis in ("on_dialout_stopped", "on_dialout_error", "on_dialin_stopped", "on_dialin_error"):
        transport.add_event_handler(ereignis, ende)

    beginn = time.monotonic()
    m = Messwerte()
    try:
        await asyncio.wait_for(
            gespraech_fuehren(
                transport,
                sitzung,
                dienste,
                rate_ein=TELEFON_RATE_EIN,
                rate_aus=TELEFON_RATE_EIN,  # SIP kann HD (G.722, 16 kHz); bei 8 kHz rechnet der Transport einmal um
                datenverzeichnis=k.datenverzeichnis,
                messwerte=m,
                bei_start=start,
            ),
            MAX_GESPRAECH_SEKUNDEN,
        )
    except TimeoutError:
        logger.warning("Anruf nach Hoechstdauer beendet")
    finally:
        dauer = time.monotonic() - beginn
        if kostenbuch is not None:
            m.mengen.stt_sekunden = dauer
            art = "sip_ausgehend" if sitzung.anruf.richtung == "ausgehend" else "sip"
            kostenbuch.gespraech_ablegen(m.mengen, k.modell, k.tts_anbieter, art, dauer, fremd=sitzung.klasse is Klasse.UNBEKANNT)
        if latenzbuch is not None:
            latenzbuch.anruf_ablegen(m.runden_ms, m.erste_ms, m.stufen)
