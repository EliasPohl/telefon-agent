"""Schutz vor Spam, Hinhalten und Kosten: Regeln einzeln und im echten Gespraechsablauf (ohne Netz und Anbieter)."""
import asyncio
import random
import time

import pytest
from pipecat.frames.frames import (
    EndFrame, FunctionCallFromLLM, InputAudioRawFrame, LLMContextFrame, LLMFullResponseEndFrame,
    LLMFullResponseStartFrame, LLMTextFrame, TranscriptionFrame, TTSAudioRawFrame,
)

from telefon_agent import pipeline as p
from telefon_agent.kern import anrufschutz as a
from telefon_agent.kern.gespraech import systemanweisung
from telefon_agent.kern.kosten import Kostenbuch, Mengen
from telefon_agent.kern.rechte import Klasse
from tests.test_kern import EIGEN, FREMD, client, rufe, sitzung

WOERTER = "Haus Wetter morgen Urlaub Katze Zeitung Suppe Fahrrad Berg Musik Garten Schule Lampe Regen Kuchen".split()
BAND = "Guten Tag, Sie haben gewonnen, bitte rufen Sie uns sofort zurueck"


# --- Regeln einzeln ----------------------------------------------------------

def test_schleife_wird_erkannt_kurze_saetze_nicht():
    s = a.Anrufschutz()
    assert [s.aeusserung(BAND) for _ in range(4)] == [None, None, "hinweis", "ende"]
    s = a.Anrufschutz()
    assert [s.aeusserung("Hallo, hoeren Sie mich denn?") for _ in range(8)] == [None] * 8


def test_langsamer_anrufer_wird_nicht_abgewuergt():
    s = a.Anrufschutz()
    for satz in ("Ja, guten Tag, hier ist, aeh, Frau Muster aus dem dritten Stock",
                 "Ich wollte, warten Sie, ich wollte wegen dem Schluessel anrufen",
                 "Also der Schluessel, der liegt noch bei mir, wissen Sie",
                 "Er kann ihn morgen abholen, am Nachmittag waere es gut"):
        assert s.pause() == "nachfragen"  # nach jeder Pause wieder eine Nachfrage, nie gleich auflegen
        assert s.aeusserung(satz) is None
    assert s.zeit(170) is None


def test_zeitlimits():
    s = a.Anrufschutz()
    assert (s.zeit(179), s.zeit(180), s.zeit(181), s.zeit(240)) == (None, "hinweis", None, "ende")
    s = a.Anrufschutz(nachricht_nach=50)
    assert s.zeit(109) is None and s.zeit(110) == "ende"
    s = a.Anrufschutz(nachricht_nach=230)  # die Nachricht verlaengert nie ueber die Hoechstdauer
    assert s.zeit(240) == "ende"
    assert a.Anrufschutz(kurz=True).zeit(100) == "ende"


def test_lage():
    assert a.lage_fuer(0.1, 0.25, 0) is a.Lage.NORMAL
    assert a.lage_fuer(0.25, 0.25, 0) is a.Lage.KURZ
    assert a.lage_fuer(0.5, 0.25, 0) is a.Lage.ABLEHNEN
    assert a.lage_fuer(0, 0.25, 50) is a.Lage.KURZ  # Spam-Nummer nie sperren: sie kann gefaelscht sein
    assert a.lage_fuer(99, 0, 0) is a.Lage.NORMAL


def test_spam_gedaechtnis():
    jetzt = time.time()
    e = [{"von": FREMD, "einstufung": "werbung", "zeit": jetzt}, {"von": FREMD, "einstufung": "stille", "zeit": jetzt},
         {"von": FREMD, "einstufung": "betrug", "zeit": jetzt - 40 * 86400}, {"von": "", "einstufung": "werbung", "zeit": jetzt},
         {"von": FREMD, "zeit": jetzt}]
    assert a.spam_anrufe(e, FREMD) == 1
    assert a.spam_anrufe(e, "") == 0


@pytest.mark.parametrize("roh,wert", [("", 0.25), ("0,5", 0.5), ("0", 0.0), ("nan", 0.25), ("-1", 0.25), ("inf", 0.25), ("x", 0.25)])
def test_grenze_aus_umgebung(monkeypatch, roh, wert):
    from telefon_agent.konfig import Konfig

    monkeypatch.setenv("MAX_FREMDKOSTEN_PRO_TAG", roh)
    assert Konfig.aus_umgebung().max_fremdkosten_pro_tag == wert


# --- Werkzeuge ---------------------------------------------------------------

def mit_auflegen(s):
    gerufen = []

    async def auflegen(art, text=""):
        gerufen.append((art, text))

    s.auflegen = auflegen
    return gerufen


def test_spam_abweisen(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    gerufen = mit_auflegen(s)
    assert not rufe(w["spam_abweisen"], "werbung", "x")["ok"]  # noch nichts gehoert
    s.schutz.aeusserung("Guten Tag, ich rufe wegen Ihres Stromvertrags an")
    assert not rufe(w["spam_abweisen"], "quatsch", "x")["ok"]
    assert gerufen == []
    assert rufe(w["spam_abweisen"], "werbung", "Stromanbieter")["ok"]
    assert gerufen == [("werbung", "Stromanbieter")]


@pytest.mark.parametrize("klasse", [Klasse.KONTAKT, Klasse.EIGENTUEMER, Klasse.ANGERUFENER])
def test_bekannte_sind_nie_spam(tmp_path, klasse):
    s, w, _ = sitzung(tmp_path, klasse)
    gerufen = mit_auflegen(s)
    s.schutz.woerter = 50
    assert not rufe(w["spam_abweisen"], "werbung", "x")["ok"] and gerufen == []


def test_nachrichten_je_gespraech_begrenzt(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert [rufe(w["nachricht_hinterlassen"], "Max", "Paket", True)["ok"] for _ in range(4)] == [True] * 3 + [False]
    assert all(e["einstufung"] == "normal" for e in s.notizbuch.alle())


def test_vorlesen_ohne_spam(tmp_path):
    from telefon_agent.kern.gespraech import abschlussnotiz

    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    rufe(w["nachricht_hinterlassen"], "Praxis", "Termin", True)
    for _ in range(6):
        abschlussnotiz(s, "werbung", "Strom")
    s.klasse = Klasse.EIGENTUEMER
    r = rufe(w["nachrichten_vorlesen"])
    assert [n["name"] for n in r["nachrichten"]] == ["Praxis"] and r["spam_oder_stille"] == 6


def test_spam_regeln_nur_fuer_unbekannte(tmp_path):
    texte = {k: systemanweisung(sitzung(tmp_path, k)[0]) for k in (Klasse.UNBEKANNT, Klasse.KONTAKT)}
    assert "spam_abweisen" in texte[Klasse.UNBEKANNT] and "spam_abweisen" not in texte[Klasse.KONTAKT]


# --- Annahme ueber das Handy (SIP) -------------------------------------------

class Verbindung:
    def __init__(self):
        self.abgelehnt = None

    async def reject(self, status=486):
        self.abgelehnt = status


class Transport:
    def __init__(self):
        self.connection = Verbindung()


def sip_annahme(tmp_path, monkeypatch, vorbereiten, nummer=FREMD):
    """Schickt einen Anruf durch den echten SIP-Eingang der App (Handy-Gateway) und gibt (Status, Sitzung) zurueck."""
    c, z = client(tmp_path, telefonie_anbieter="sip", sip_modus="server", sip_gateway_benutzer="g", sip_gateway_passwort="p")
    z.kostenbuch = Kostenbuch(str(tmp_path))
    vorbereiten(z)
    gefuehrt, transport = [], Transport()

    async def fuehren(_t, s, *_a):
        gefuehrt.append(s)

    monkeypatch.setattr(p, "sip_anruf_fuehren", fuehren)

    class Sip:
        async def bereitschaft(self, gespraech):
            kopf = {"P-Asserted-Identity": f"<tel:{nummer}>"} if nummer else {}
            await gespraech(transport, {"sipFrom": "sip:g@h", "sipHeaders": kopf}, None)

    z.sip = Sip()
    with c:
        time.sleep(0.2)
    return transport.connection.abgelehnt, (gefuehrt or [None])[0]


def kosten_fremd(z, usd):
    minuten = usd / z.kostenbuch.preise["stt"]["nova-3"]["je_minute"]
    z.kostenbuch.gespraech_ablegen(Mengen(stt_sekunden=minuten * 60), z.konfig.modell, "pocket", "sip", 1, fremd=True)


def test_sip_normal_kurz_ablehnen(tmp_path, monkeypatch):
    ab, s = sip_annahme(tmp_path / "1", monkeypatch, lambda z: None)
    assert ab is None and s.anruf.von == FREMD and not s.schutz.kurz
    ab, s = sip_annahme(tmp_path / "2", monkeypatch, lambda z: kosten_fremd(z, 0.3))
    assert ab is None and s.schutz.kurz
    ab, s = sip_annahme(tmp_path / "3", monkeypatch, lambda z: kosten_fremd(z, 0.6))
    assert ab == 486 and s is None
    # Bekannte kommen auch dann durch
    ab, s = sip_annahme(tmp_path / "4", monkeypatch, lambda z: kosten_fremd(z, 0.6), nummer=EIGEN)
    assert ab is None and s.klasse is Klasse.KONTAKT


def test_sip_spamnummer_bekommt_kurzmodus(tmp_path, monkeypatch):
    def spam(z):
        for _ in range(2):
            z.notizbuch.ablegen({"von": FREMD, "einstufung": "werbung"})

    ab, s = sip_annahme(tmp_path, monkeypatch, spam)
    assert ab is None and s.schutz.kurz


def test_kosten_nennt_fremde(tmp_path):
    c, z = client(tmp_path)
    z.kostenbuch = Kostenbuch(str(tmp_path))
    kosten_fremd(z, 0.1)
    z.kostenbuch.gespraech_ablegen(Mengen(stt_sekunden=600), z.konfig.modell, "pocket", "sip", 600)
    r = c.get("/verwaltung/kosten", headers={"Authorization": "Bearer tok"}).json()
    assert r["heute_fremd"] == pytest.approx(0.1) and r["heute"] > r["heute_fremd"] and r["grenze_fremd_pro_tag"] == 0.25


# --- Ganzes Gespraech durch gespraech_fuehren --------------------------------

def gespraech(tmp_path, monkeypatch, sagt=(), antwort=None, ansage=None, anrufer_legt_auf=False):
    """Fuehrt ein Gespraech mit Attrappen fuer Erkennung, Modell und Stimme. Gibt (Dauer, Gesprochenes, Notizen) zurueck."""
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.services.llm_service import LLMService
    from pipecat.services.settings import LLMSettings
    from pipecat.services.tts_service import TTSService
    from pipecat.transports.base_input import BaseInputTransport
    from pipecat.transports.base_output import BaseOutputTransport
    from pipecat.transports.base_transport import BaseTransport, TransportParams

    gesprochen = []

    class Ein(BaseInputTransport):
        async def start(self, frame):
            await super().start(frame)
            await self.set_transport_ready(frame)

    class Aus(BaseOutputTransport):
        async def start(self, frame):
            await super().start(frame)
            await self.set_transport_ready(frame)

        async def write_audio_frame(self, frame):
            await asyncio.sleep(len(frame.audio) / 2 / frame.sample_rate)
            return True

    class T(BaseTransport):
        def __init__(self):
            super().__init__()
            par = TransportParams(audio_in_enabled=True, audio_out_enabled=True)
            self.ein, self.aus = Ein(par), Aus(par)
            self._register_event_handler("on_client_connected")
            self._register_event_handler("on_client_disconnected")

        def input(self):
            return self.ein

        def output(self):
            return self.aus

    class Llm(LLMService):
        def __init__(self):
            super().__init__(settings=LLMSettings(model="x", system_instruction="x"))

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if not isinstance(frame, LLMContextFrame):
                await self.push_frame(frame, direction)
                return
            text = antwort() if callable(antwort) else antwort or "Aha."
            if isinstance(text, tuple):
                name, args = text
                await self.run_function_calls([FunctionCallFromLLM(
                    function_name=name, tool_call_id="1", arguments=args, context=frame.context)])
                return
            await self.push_frame(LLMFullResponseStartFrame())
            await self.push_frame(LLMTextFrame(text))
            await self.push_frame(LLMFullResponseEndFrame())

    class Tts(TTSService):
        def __init__(self):
            super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=16000)

        def can_generate_metrics(self):
            return False

        async def run_tts(self, text, context_id):
            gesprochen.append(text)
            yield TTSAudioRawFrame(audio=b"\x10\x10" * 1600, sample_rate=16000, num_channels=1, context_id=context_id)

    class Dienste:
        stt = staticmethod(lambda: Durch())
        llm = staticmethod(lambda _s: Llm())
        tts = staticmethod(Tts)

        @staticmethod
        async def ansage_audio(*_a):
            return ansage

    class Durch(FrameProcessor):
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            await self.push_frame(frame, direction)

    monkeypatch.setattr(p, "STILLE_SEKUNDEN", 3 if anrufer_legt_auf else 0.6)
    s, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    t = T()

    async def ablauf():
        async def start():
            await t._call_event_handler("on_client_connected", None)

        async def anrufer():
            await asyncio.sleep(1)
            for pause, text in sagt:
                await t.ein.push_frame(TranscriptionFrame(text=text, user_id="", timestamp="", finalized=True))
                await asyncio.sleep(pause)
            if anrufer_legt_auf:
                await t._call_event_handler("on_client_disconnected", None)

        async def rauschen():  # Stille im Ton, damit VAD und Smart Turn laufen
            while True:
                await t.ein.push_audio_frame(InputAudioRawFrame(audio=b"\0\0" * 320, sample_rate=16000, num_channels=1))
                await asyncio.sleep(0.02)

        neben = [asyncio.create_task(anrufer()), asyncio.create_task(rauschen())]
        try:
            await asyncio.wait_for(p.gespraech_fuehren(
                t, s, Dienste, rate_ein=16000, rate_aus=16000, datenverzeichnis=str(tmp_path), bei_start=start), 30)
        finally:
            for n in neben:
                n.cancel()

    beginn = time.monotonic()
    asyncio.run(ablauf())
    return time.monotonic() - beginn, gesprochen, s.notizbuch.alle()


@pytest.mark.parametrize("ansage", [None, b"\x10\x10" * 4000])  # b"...": Begruessung aus dem Cache
def test_stille_fragt_nach_und_legt_auf(tmp_path, monkeypatch, ansage):
    _, gesprochen, notizen = gespraech(tmp_path, monkeypatch, ansage=ansage)
    assert gesprochen[-2:] == [a.NACHFRAGE_STILLE, a.ABSCHIED["stille"]]
    assert [n["einstufung"] for n in notizen] == ["stille"]


def test_werbung_wird_sofort_beendet(tmp_path, monkeypatch):
    _, gesprochen, notizen = gespraech(
        tmp_path, monkeypatch, sagt=[(1.5, "Guten Tag, ich habe ein tolles Stromangebot fuer Sie")], anrufer_legt_auf=True,  # legt mitten im Abschied auf
       
        antwort=lambda: ("spam_abweisen", {"art": "werbung", "zusammenfassung": "Stromanbieter"}))
    assert "kein Interesse" in " ".join(gesprochen)
    assert [(n["einstufung"], n["anliegen"], n["von"]) for n in notizen] == [("werbung", "Stromanbieter", FREMD)]


NOTIZ = ("nachricht_hinterlassen", {"name": "unbekannt", "anliegen": "Schluessel liegt bei der Nachbarin", "rueckruf": False})
SCHLUESSEL_SATZ = "Der Schluessel liegt noch bei mir, hier ist die Nachbarin"


@pytest.mark.parametrize("legt_auf", [False, True])
def test_anliegen_geht_nicht_verloren(tmp_path, monkeypatch, legt_auf):
    """Nami fragt nach, der Anrufer verstummt oder legt auf: das Gesagte wird trotzdem notiert, genau einmal."""
    runden = []

    def antwort():
        runden.append(1)
        return "Moechten Sie einen Rueckruf?" if len(runden) == 1 else NOTIZ

    _, gesprochen, notizen = gespraech(tmp_path, monkeypatch, sagt=[(1.5, SCHLUESSEL_SATZ)], antwort=antwort, anrufer_legt_auf=legt_auf)
    assert [(n["einstufung"], n["anliegen"]) for n in notizen] == [("normal", NOTIZ[1]["anliegen"])]
    assert (a.ABSCHIED["stille"] in gesprochen) is not legt_auf
    assert len(runden) == 2


def test_auflegen_mitten_im_satz_und_modell_versagt(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "RETTEN_MODELL", 0.5)
    _, _, notizen = gespraech(tmp_path, monkeypatch, sagt=[(0, SCHLUESSEL_SATZ)], antwort="Aha.", anrufer_legt_auf=True)
    assert len(notizen) == 1 and "nicht notiert" in notizen[0]["anliegen"]


def test_auflegen_ohne_ein_wort_beendet_sofort(tmp_path, monkeypatch):
    dauer, _, notizen = gespraech(tmp_path, monkeypatch, anrufer_legt_auf=True)
    assert dauer < 5 and notizen == []


def test_anruf_beenden_erinnert_einmal_an_die_nachricht(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert rufe(w["anruf_beenden"])["ok"]  # nichts gesagt: nichts zu notieren
    s.schutz.aeusserung(SCHLUESSEL_SATZ)
    assert [rufe(w["anruf_beenden"])["ok"] for _ in range(2)] == [False, True]


def test_zeitlimit_endet_auch_wenn_der_anrufer_weiterredet(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "FRISTEN_FREMD", a.Fristen(1, 3))
    monkeypatch.setattr(p, "RETTEN_MODELL", 0.5)
    dauer, gesprochen, notizen = gespraech(
        tmp_path, monkeypatch, sagt=[(0.4, " ".join(random.sample(WOERTER, 7))) for _ in range(60)])
    assert dauer < 12 and "Ich muss jetzt leider auflegen" in " ".join(gesprochen)
    assert "Auf Wiederhören" in gesprochen[-1]  # nach dem Abschied sagt das Modell nichts mehr
    assert [n["einstufung"] for n in notizen] == ["zeitlimit"]
