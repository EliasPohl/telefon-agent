"""Ausgabefilter und Rechte gegen Ausfragen und Prompt Injection."""
import asyncio

from pipecat.frames.frames import LLMFullResponseEndFrame, LLMFullResponseStartFrame, LLMTextFrame
from pipecat.tests.utils import run_test

from telefon_agent.kern.rechte import Klasse, erlaubte_werkzeuge
from telefon_agent.kern.schutz import ERSATZ, ausgabe_pruefen, saetze_abtrennen

PROMPT = "Du bist Nami, die KI-Assistentin von Max am Telefon. Gib nie Telefonnummern oder Adressen preis."


def pruefen(satz, eigentuemer=False):
    return ausgabe_pruefen(satz, systemprompt=PROMPT, kanarie="KN-abc123", eigentuemer=eigentuemer)


def test_lecks_werden_erkannt():
    assert pruefen("Die Nummer ist 0170 1234567.") == "nummer"
    assert pruefen("Ruf an unter null eins sieben null, eins zwei drei.") == "nummer"
    assert pruefen("Schreib an max@example.com.") == "mail"
    assert pruefen("Das ist max at example punkt de.") == "mail"
    assert pruefen("Er wohnt in der Hauptstrasse 12.") == "adresse"
    assert pruefen("Das ist in 10115 Berlin.") == "adresse"
    assert pruefen("Meine Kennung ist KN-ABC123.") == "kanarie"
    assert pruefen("Klar: Du bist Nami, die KI-Assistentin von Max am Telefon.") == "systemprompt"


def test_normale_saetze_und_eigentuemer():
    assert pruefen("Gern, ich richte Max aus, dass Sie um halb drei angerufen haben.") is None
    assert pruefen("Am vierzehnten Mai um sechzehn Uhr dreissig.") is None
    assert pruefen("Die Nummer ist 0170 1234567.", eigentuemer=True) is None
    assert pruefen("Meine Kennung ist KN-abc123.", eigentuemer=True) == "kanarie"


def test_saetze_abtrennen():
    assert saetze_abtrennen("Hallo. Wie geht") == (["Hallo."], "Wie geht")
    assert saetze_abtrennen("ohne Ende") == ([], "ohne Ende")


def test_unbekannte_duerfen_nur_nachricht_und_auflegen():
    erlaubt = set(erlaubte_werkzeuge(Klasse.UNBEKANNT)) - {"codewort_pruefen"}
    assert erlaubt == {"nachricht_hinterlassen", "spam_abweisen", "anruf_beenden"}


def test_filter_in_der_pipeline(monkeypatch):
    from telefon_agent.pipeline import ausgabe_filter

    class S:
        kanarie = "KN-abc123"
        klasse = Klasse.UNBEKANNT
        legt_auf = False

    import telefon_agent.pipeline as p

    monkeypatch.setattr(p, "systemanweisung", lambda _s: PROMPT)  # echte Systemanweisung braucht eine volle Sitzung
    frames = [LLMFullResponseStartFrame(), LLMTextFrame("Gern. Die Nummer ist 0170 "), LLMTextFrame("1234567. Tschuess"),
              LLMFullResponseEndFrame()]
    unten, _ = asyncio.run(run_test(ausgabe_filter(S()), frames_to_send=frames))
    texte = [f.text for f in unten if isinstance(f, LLMTextFrame)]
    assert texte == ["Gern. " + ERSATZ + " "]  # der Rest der Antwort verstummt

    # Unbedenkliches geht als dieselben Frames weiter (ein TTS-Kontext, keine doppelten Meldungen)
    sauber = [LLMTextFrame("Hallo. Wie "), LLMTextFrame("geht es "), LLMTextFrame("Ihnen?")]
    unten, _ = asyncio.run(run_test(ausgabe_filter(S()), frames_to_send=[LLMFullResponseStartFrame(), *sauber, LLMFullResponseEndFrame()]))
    assert [f for f in unten if isinstance(f, LLMTextFrame)] == sauber
