import asyncio

import pytest
from fastapi.testclient import TestClient

from telefon_agent.adapter.schluessel import LokalSchluessel
from telefon_agent.adapter.telefonie_twilio import signatur, signatur_gueltig, twiml_stream
from telefon_agent.app import Zustand, app_bauen
from telefon_agent.adapter.brain_stub import BrainNichtVerbunden
from telefon_agent.adapter.telefonie_twilio import TwilioTelefonie
from telefon_agent.kern.gespraech import Sitzung, systemanweisung, werkzeuge
from telefon_agent.kern.notizen import Notizbuch
from telefon_agent.kern.rechte import Klasse, Recht, codewort_stimmt, klasse_fuer, recht
from telefon_agent.konfig import Konfig
from telefon_agent.ports import Anrufinfo

SCHLUESSEL = "11" * 32
EIGEN = "+4915100000001"
KONTAKT = "+4915100000002"
FREMD = "+4915100000009"


def konfig(**extra):
    basis = dict(
        oeffentlicher_host="p8080.test.rofl.app",
        anthropic_api_key="x",
        deepgram_api_key="x",
        twilio_account_sid="AC1",
        twilio_auth_token="geheim",
        twilio_nummer="+15550000000",
        eigentuemer_nummern=[EIGEN],
        kontakt_nummern=[KONTAKT],
        codewort="Kartoffelsalat",
        codewort_gesprochen=True,
        telefonie_anbieter="twilio",
        eigentuemer_pin="4711",
        anruf_ziele_erlaubt=[KONTAKT],
        max_ausgehend_pro_tag=1,
        verwaltung_token="tok",
        schluessel_quelle="lokal",
        lokaler_schluessel_hex=SCHLUESSEL,
    )
    basis.update(extra)
    return Konfig(**basis)


# --- Rechtetabelle -----------------------------------------------------------

def test_unbekannte_duerfen_nur_nachricht():
    assert recht("nachricht_hinterlassen", Klasse.UNBEKANNT) is Recht.JA
    for w in ("brain_suche", "nachrichten_vorlesen", "an_eigentuemer_weiterleiten"):
        assert recht(w, Klasse.UNBEKANNT) is Recht.NEIN


def test_unbekanntes_werkzeug_immer_nein():
    assert recht("geld_ueberweisen", Klasse.EIGENTUEMER) is Recht.NEIN


def test_eigentuemer_nummer_allein_ist_nur_kontakt():
    assert klasse_fuer(EIGEN, [EIGEN], []) is Klasse.KONTAKT
    assert klasse_fuer(FREMD, [EIGEN], [KONTAKT]) is Klasse.UNBEKANNT


def test_codewort():
    assert codewort_stimmt("kartoffel salat", "Kartoffelsalat")
    assert not codewort_stimmt("kartoffel", "Kartoffelsalat")
    assert not codewort_stimmt("", "")


# --- Notizen -----------------------------------------------------------------

def test_notizen_verschluesselt(tmp_path):
    nb = Notizbuch(LokalSchluessel(SCHLUESSEL).datenschluessel("nachrichten"), str(tmp_path))
    nb.ablegen({"anliegen": "Bitte zurueckrufen wegen Paket"})
    roh = (tmp_path / "nachrichten.enc").read_text()
    assert "Paket" not in roh
    assert nb.alle()[0]["anliegen"].endswith("Paket")
    falsch = Notizbuch(b"\x00" * 32, str(tmp_path))
    with pytest.raises(Exception):
        falsch.alle()


# --- Werkzeuge im Gespraech --------------------------------------------------

class Params:
    def __init__(self):
        self.ergebnis = None

    async def result_callback(self, wert, **_):
        self.ergebnis = wert


def sitzung(tmp_path, klasse, richtung="eingehend", **extra):
    k = konfig(datenverzeichnis=str(tmp_path), **extra)
    weitergeleitet = []

    async def weiter():
        weitergeleitet.append(True)
        return True

    async def ende():
        return None

    s = Sitzung(
        konfig=k,
        anruf=Anrufinfo("CA1", FREMD, "+1555", richtung),
        klasse=klasse,
        notizbuch=Notizbuch(LokalSchluessel(SCHLUESSEL).datenschluessel("nachrichten"), str(tmp_path)),
        brain=BrainNichtVerbunden(),
        weiterleiten=weiter,
        beenden=ende,
    )
    return s, {f.__name__: f for f in werkzeuge(s)}, weitergeleitet


def rufe(f, *args):
    p = Params()
    asyncio.run(f(p, *args))
    return p.ergebnis


def test_unbekannter_kann_nichts_vorlesen(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert rufe(w["nachricht_hinterlassen"], "Max", "Paket", True)["ok"]
    assert not rufe(w["nachrichten_vorlesen"])["ok"]
    assert not rufe(w["an_eigentuemer_weiterleiten"], True)["ok"]


def test_codewort_hebt_auf_eigentuemer_und_sperrt_nach_zwei_fehlern(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert not rufe(w["codewort_pruefen"], "falsch")["ok"]
    assert rufe(w["codewort_pruefen"], "Kartoffelsalat")["ok"]
    assert s.klasse is Klasse.EIGENTUEMER
    s2, w2, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    rufe(w2["codewort_pruefen"], "a")
    rufe(w2["codewort_pruefen"], "b")
    assert not rufe(w2["codewort_pruefen"], "Kartoffelsalat")["ok"]
    assert s2.klasse is Klasse.UNBEKANNT


def test_weiterleiten_nur_mit_bestaetigung(tmp_path):
    s, w, weiter = sitzung(tmp_path, Klasse.KONTAKT)
    assert not rufe(w["an_eigentuemer_weiterleiten"], False)["ok"]
    assert weiter == []
    assert rufe(w["an_eigentuemer_weiterleiten"], True)["ok"]
    assert weiter == [True]


def test_systemanweisung_enthaelt_ki_hinweis(tmp_path):
    s, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert "KI-Assistentin" in systemanweisung(s)
    s2, _, _ = sitzung(tmp_path, Klasse.ANGERUFENER, richtung="ausgehend")
    assert "dass du eine KI bist" in systemanweisung(s2)


# --- Twilio und Server -------------------------------------------------------

def test_signatur_beispiel_aus_twilio_doku():
    # Beispiel aus der Twilio-Dokumentation, gegengeprueft mit twilio.request_validator
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234", "From": "+12349013030", "To": "+18005551212"}
    assert signatur("12345", url, params) == "0/KCTR6DLpKmkAf8muzZqo1nDgQ="
    assert not signatur_gueltig("12345", url, params, "falsch")


def test_twiml_escaping():
    import xml.etree.ElementTree as ET

    baum = ET.fromstring(twiml_stream('wss://h/ws/a"b', {"x": "<y>"}))
    stream = baum.find("Connect/Stream")
    assert stream.get("url") == 'wss://h/ws/a"b'
    assert stream.find("Parameter").get("value") == "<y>"


def client(tmp_path, **extra):
    k = konfig(datenverzeichnis=str(tmp_path), **extra)
    z = Zustand(
        konfig=k,
        notizbuch=Notizbuch(LokalSchluessel(SCHLUESSEL).datenschluessel("nachrichten"), str(tmp_path)),
        telefonie=TwilioTelefonie("AC1", "geheim", "+1555"),
        brain=BrainNichtVerbunden(),
        dienste=None,
    )
    return TestClient(app_bauen(z)), z


def test_webhook_ohne_signatur_abgelehnt(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/twilio/anruf", data={"From": FREMD}).status_code == 403


def test_webhook_mit_signatur_liefert_stream_mit_einmal_token(tmp_path):
    c, z = client(tmp_path)
    daten = {"CallSid": "CA1", "From": FREMD, "To": "+1555"}
    sig = signatur("geheim", "https://p8080.test.rofl.app/twilio/anruf", daten)
    r = c.post("/twilio/anruf", data=daten, headers={"X-Twilio-Signature": sig})
    assert r.status_code == 200
    assert "wss://p8080.test.rofl.app/twilio/ws/" in r.text
    token = r.text.split("/twilio/ws/")[1].split('"')[0]
    assert z.token_einloesen(token) is not None
    assert z.token_einloesen(token) is None  # nur einmal


def test_spam_bremse_fuer_unbekannte(tmp_path):
    c, _ = client(tmp_path)
    daten = {"CallSid": "CA1", "From": FREMD, "To": "+1555"}
    sig = signatur("geheim", "https://p8080.test.rofl.app/twilio/anruf", daten)
    texte = [c.post("/twilio/anruf", data=daten, headers={"X-Twilio-Signature": sig}).text for _ in range(4)]
    assert "<Stream" in texte[2] and "<Hangup/>" in texte[3]


def test_websocket_ohne_gueltiges_token_wird_geschlossen(tmp_path):
    c, _ = client(tmp_path)
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/twilio/ws/erfunden") as ws:
            ws.receive_text()


def test_verwaltung(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/verwaltung/nachrichten").status_code == 401
    assert c.get("/verwaltung/nachrichten", headers={"Authorization": "Bearer falsch"}).status_code == 401
    antwort = c.get("/verwaltung/nachrichten", headers={"Authorization": "Bearer tok"}).json()
    assert antwort["nachrichten"] == [] and antwort["vertrauen"] == "unvertrauenswuerdig"
    r = c.post("/verwaltung/anruf", json={"ziel": FREMD, "anlass": "x"}, headers={"Authorization": "Bearer tok"})
    assert r.status_code == 403


def test_gesund_nennt_keine_werte(tmp_path):
    c, _ = client(tmp_path, anthropic_api_key="")
    r = c.get("/gesund").json()
    assert r["fehlt"] == ["ANTHROPIC_API_KEY"]
    assert "geheim" not in str(r)


def test_pipecat_bausteine_lassen_sich_bauen(tmp_path):
    pytest.importorskip("pipecat")
    from pipecat.processors.aggregators.llm_context import LLMContext

    from telefon_agent.adapter.sprachdienste import Sprachdienste

    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    kontext = LLMContext(tools=list(w.values()))
    namen = {t.name for t in kontext.tools.standard_tools}
    assert namen == set(w)
    d = Sprachdienste(konfig(tts_anbieter="deepgram"))
    d.stt()
    d.llm(systemanweisung(s))
    d.tts()


def test_latenz_auswertung(tmp_path):
    from telefon_agent.kern.latenz import Latenzbuch

    lb = Latenzbuch(str(tmp_path))
    lb.anruf_ablegen([600, 700, 750, 1300], 900)
    lb.anruf_ablegen([650], None)
    a = lb.auswertung()
    assert a["anrufe"] == 2 and a["runden"] == 5
    assert a["median_ms"] == 700 and a["p95_ms"] == 1300
    assert a["ziel_erreicht"]


def test_host_aus_anfrage_wenn_nicht_gesetzt(tmp_path):
    c, _ = client(tmp_path, oeffentlicher_host="")
    daten = {"CallSid": "CA1", "From": FREMD, "To": "+1555"}
    sig = signatur("geheim", "https://p8080.m9.rofl.app/twilio/anruf", daten)
    r = c.post("/twilio/anruf", data=daten, headers={"X-Twilio-Signature": sig, "Host": "p8080.m9.rofl.app"})
    assert r.status_code == 200 and "wss://p8080.m9.rofl.app/twilio/ws/" in r.text


def test_kosten_berechnung_und_summen(tmp_path):
    from telefon_agent.kern.kosten import Kostenbuch, Mengen, kosten_berechnen, preise_laden

    preise = preise_laden()
    m = Mengen(eingabe_tokens=1_000_000, ausgabe_tokens=1_000_000, stt_sekunden=60, tts_zeichen=1000)
    k = kosten_berechnen(m, preise, "claude-haiku-5-5", "deepgram", "browser", 60)
    assert k["llm"] == 0.6 and k["telefonie"] == 0
    assert k["stt"] == preise["stt"]["nova-3"]["je_minute"]
    assert k["summe"] == round(0.6 + k["stt"] + 0.03, 6)

    kb = Kostenbuch(str(tmp_path))
    jetzt = 1_800_000_000
    kb.gespraech_ablegen(m, "claude-haiku-5-5", "deepgram", "browser", 60, jetzt=jetzt)
    kb.gespraech_ablegen(Mengen(), "claude-haiku-5-5", "pocket", "twilio", 120, jetzt=jetzt - 40 * 86400)
    a = kb.auswertung(jetzt=jetzt)
    assert a["gespraeche"] == 2 and a["heute"] == k["summe"]
    assert a["gesamt"] == round(k["summe"] + 2 * preise["telefonie_je_minute"]["twilio"]["preis"], 6)
    assert a["letzte"][0]["zeit"] == jetzt and "anliegen" not in str(a)


def test_kosten_route_braucht_token(tmp_path):
    from telefon_agent.kern.kosten import Kostenbuch

    c, z = client(tmp_path)
    z.kostenbuch = Kostenbuch(str(tmp_path))
    assert c.get("/verwaltung/kosten").status_code == 401
    r = c.get("/verwaltung/kosten", headers={"Authorization": f"Bearer {z.konfig.verwaltung_token}"})
    assert r.status_code == 200 and r.json()["gesamt"] == 0


# --- PIN per Telefontasten, Ansage, Latenz je Stufe, UDP-Probe ---------------

def tasten(s, folge):
    from telefon_agent.kern.gespraech import pin_taste

    return [pin_taste(s, t) for t in folge][-1]


def test_pin_hebt_auf_eigentuemer_und_sperrt_nach_zwei_fehlern(tmp_path):
    s, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert tasten(s, "12#") == "falsch"
    assert tasten(s, "9*4711#") == "ok"  # Stern loescht die Eingabe
    assert s.klasse is Klasse.EIGENTUEMER and s.pin_puffer == ""
    s2, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    assert tasten(s2, "1#") == "falsch"
    assert tasten(s2, "2#") == "gesperrt"
    assert tasten(s2, "4711#") == "gesperrt"
    assert s2.klasse is Klasse.UNBEKANNT


def test_ohne_pin_kein_eigentuemer(tmp_path):
    from telefon_agent.kern.rechte import pin_stimmt

    assert not pin_stimmt("", "") and not pin_stimmt("1234", "") and pin_stimmt("1234", "1234")


def test_codewort_nur_hinter_schalter(tmp_path):
    s, w, _ = sitzung(tmp_path, Klasse.UNBEKANNT, codewort_gesprochen=False)
    assert "codewort_pruefen" not in w
    assert "Telefontasten" in systemanweisung(s)


def test_ansage_ehrlich_und_mit_ki_hinweis(tmp_path):
    from telefon_agent.kern.gespraech import ansage

    s, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
    text = ansage(s)
    assert "KI-Assistentin" in text and "KI-Diensten verarbeitet" in text
    assert "nicht aufgezeichnet" not in text
    s2, _, _ = sitzung(tmp_path, Klasse.ANGERUFENER, richtung="ausgehend")
    assert ansage(s2) is None


def test_latenz_je_stufe(tmp_path):
    from telefon_agent.kern.latenz import Latenzbuch
    from telefon_agent.pipeline import stufe_aus_prozessor

    assert stufe_aus_prozessor("DeepgramSTTService#0") == "stt"
    assert stufe_aus_prozessor("AnthropicLLMService#0") == "llm"
    assert stufe_aus_prozessor("PocketTTSService#0") == "tts"
    lb = Latenzbuch(str(tmp_path))
    lb.anruf_ablegen([900], 800, {"stt": [200, 300], "llm": [500], "tts": [250]})
    st = lb.auswertung()["stufen"]
    assert st["stt"] == {"anzahl": 2, "p50_ms": 200, "p95_ms": 300}
    assert st["llm"]["p50_ms"] == 500


def test_stun_antwort_lesen():
    import struct

    from telefon_agent.adapter.stun import MAGIC, anfrage, antwort_lesen

    tid = bytes(range(12))
    assert len(anfrage(tid)) == 20
    ip = struct.unpack("!I", bytes([203, 0, 113, 7]))[0] ^ MAGIC
    attr = struct.pack("!HHBBH", 0x0020, 8, 0, 1, 0) + struct.pack("!I", ip)
    antwort = struct.pack("!HHI", 0x0101, len(attr), MAGIC) + tid + attr
    assert antwort_lesen(antwort, tid) == "203.0.113.7"
    assert antwort_lesen(antwort, bytes(12)) is None


def test_gesund_meldet_udp(tmp_path):
    c, z = client(tmp_path)
    z.udp = {"udp_raus": False, "oeffentliche_ip": None}
    r = c.get("/gesund").json()
    assert r["udp_raus"] is False and "oeffentliche_ip" in r


# --- SIP (ohne baresip testbar) ----------------------------------------------

def test_sip_nummer_aus_adresse():
    from telefon_agent.adapter.telefonie_sip import sip_nummer, stun_parameter, ziel_uri

    assert sip_nummer("sip:030123456@sip.example.com") == "+4930123456"
    assert sip_nummer('"Name" <sip:004930123456@sip.example.com;user=phone>') == "+4930123456"
    assert sip_nummer("sip:+4930123456@sip.example.com") == "+4930123456"
    assert sip_nummer("sip:anonymous@anonymous.invalid") == ""
    assert ziel_uri("+4930123456", "sip.example.com") == "sip:+4930123456@sip.example.com"
    assert stun_parameter("stun.example.com:3478") == ("medianat=stun", "stunserver=stun:stun.example.com:3478")
    assert stun_parameter("") == ()


def test_sip_pflichtwerte_und_gesund(tmp_path):
    from telefon_agent.adapter.telefonie_sip import SipTelefonie

    k = konfig(telefonie_anbieter="sip", sip_server="sip.example.com")
    assert k.fehlende_pflichtwerte() == ["SIP_BENUTZER", "SIP_PASSWORT"]
    c, z = client(tmp_path, telefonie_anbieter="sip")
    z.sip = SipTelefonie(z.konfig)
    z.udp = {"udp_raus": True, "oeffentliche_ip": None}
    r = c.get("/gesund").json()
    assert r["telefonie"] == "sip" and r["sip_registriert"] is False


def test_sip_ausgehend_nur_registriert_und_erlaubt(tmp_path):
    from telefon_agent.adapter.telefonie_sip import SipTelefonie

    c, z = client(tmp_path, telefonie_anbieter="sip")
    z.sip = SipTelefonie(z.konfig)
    kopf = {"Authorization": "Bearer tok"}
    assert c.post("/verwaltung/anruf", json={"ziel": FREMD, "anlass": "x"}, headers=kopf).status_code == 403
    assert c.post("/verwaltung/anruf", json={"ziel": KONTAKT, "anlass": "x"}, headers=kopf).status_code == 503
    assert z.ausgehend_heute[1] == 0  # nicht registriert zaehlt nicht aufs Tageslimit


def test_unbekannte_hoechstens_drei_anrufe_pro_stunde(tmp_path, monkeypatch):
    import telefon_agent.app as app_modul

    _, z = client(tmp_path)
    jetzt = [1000.0]
    monkeypatch.setattr(app_modul.time, "time", lambda: jetzt[0])
    assert [z.unbekannt_zu_oft(FREMD) for _ in range(4)] == [False, False, False, True]
    assert z.unbekannt_zu_oft("+4930999") is False  # andere Nummer zaehlt getrennt
    # Unterdrueckte Nummern teilen sich ein Konto ("anonym")
    assert [z.unbekannt_zu_oft("") for _ in range(9)] == [False] * 8 + [True]  # unterdrueckt: gemeinsamer, groesserer Topf
    jetzt[0] += 3601  # nach einer Stunde wieder frei
    assert z.unbekannt_zu_oft(FREMD) is False


class FakeBrain:
    def __init__(self):
        self.notizen = []

    def verbunden(self):
        return True

    async def suche(self, frage):
        return f"Treffer: {frage}"

    async def notiz_ablegen(self, titel, text):
        self.notizen.append((titel, text))
        return True


def test_brain_nur_fuer_bestaetigten_eigentuemer(tmp_path):
    for klasse in Klasse:
        s, w, _ = sitzung(tmp_path, klasse)
        s.brain = FakeBrain()
        darf = klasse is Klasse.EIGENTUEMER
        assert rufe(w["brain_suche"], "Projekt?")["ok"] is darf
        assert rufe(w["brain_notiz"], "Idee", "Text")["ok"] is darf
        assert len(s.brain.notizen) == darf
        # Nachrichten von Anrufern bleiben im Notizbuch und gehen nie ins Brain
        rufe(w["nachricht_hinterlassen"], "Max", "Paket", True)
        assert len(s.brain.notizen) == darf
