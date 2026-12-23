"""Tasten am Klang (Handy-Gateway): erkennen, stummschalten, nicht mit Sprache verwechseln."""
import asyncio

import numpy as np
from pipecat.frames.frames import InputAudioRawFrame, InputDTMFFrame, KeypadEntry
from pipecat.tests.utils import run_test

from telefon_agent.kern.rechte import Klasse, PinSperre
from telefon_agent.kern.tasten import HOCH, TASTEN, TIEF, Tastenerkennung
from tests.test_kern import sitzung

RATE = 16000


def ton(taste: str, sekunden: float = 0.1, tief: float = 4000, hoch: float = 5000) -> np.ndarray:
    i = next(n for n, z in enumerate(TASTEN) if taste in z)
    t = np.arange(int(RATE * sekunden)) / RATE
    return tief * np.sin(2 * np.pi * TIEF[i] * t) + hoch * np.sin(2 * np.pi * HOCH[TASTEN[i].index(taste)] * t)


def folge(tasten: str, pause: float = 0.08, rauschen: float = 150, **kw) -> bytes:
    teile = [np.zeros(int(RATE * 0.1))]
    for z in tasten:
        teile += [ton(z, **kw), np.zeros(int(RATE * pause))]
    x = np.concatenate(teile)
    x += np.random.default_rng(1).normal(0, rauschen, len(x))
    return x.clip(-32768, 32767).astype(np.int16).tobytes()


def erkennen(daten: bytes, ms: int = 20) -> tuple[str, bytes]:
    e, gefunden, aus = Tastenerkennung(RATE), [], b""
    n = RATE * ms // 1000 * 2
    for i in range(0, len(daten), n):
        tasten, stumm = e.verarbeiten(daten[i : i + n])
        gefunden += tasten
        aus += stumm
    return "".join(gefunden), aus


def test_alle_tasten_auch_doppelte_und_andere_stueckgroessen():
    for ms in (10, 20, 30, 60):
        assert erkennen(folge("1123456789*0#"), ms)[0] == "1123456789*0#"
    assert erkennen(folge("4711#", tief=6000, hoch=2500))[0] == "4711#"  # Hoehen vom Codec gedaempft


def test_toene_werden_stumm():
    roh = folge("4711#", rauschen=0)
    stumm = np.frombuffer(erkennen(roh)[1], dtype=np.int16).astype(float)
    laut = np.frombuffer(roh, dtype=np.int16).astype(float)
    assert (stumm @ stumm) < 0.2 * (laut @ laut)


def test_rauschen_und_sprachaehnlicher_klang_sind_keine_tasten():
    rng = np.random.default_rng(2)
    t = np.arange(RATE * 5) / RATE
    grund = 2 * np.pi * np.cumsum(140 + 40 * np.sin(2 * np.pi * 0.7 * t)) / RATE
    stimme = sum(3000 / k * np.sin(k * grund) for k in range(1, 25))
    for x in (rng.normal(0, 3000, RATE * 5), stimme):
        daten = x.astype(np.int16).tobytes()
        assert erkennen(daten) == ("", daten)


def test_pin_ueber_toene_in_der_pipeline(tmp_path, monkeypatch):
    from telefon_agent.pipeline import pin_prozessor

    def lauf(frames, toene):
        s, _, _ = sitzung(tmp_path, Klasse.UNBEKANNT)
        ergebnisse = []

        async def melden(e):
            ergebnisse.append(e)

        asyncio.run(run_test(pin_prozessor(s, melden, toene=toene), frames_to_send=frames))
        return s.klasse, ergebnisse

    roh = folge("4711#")
    frames = [InputAudioRawFrame(audio=roh[i : i + 640], sample_rate=RATE, num_channels=1) for i in range(0, len(roh), 640)]
    assert lauf(frames, True) == (Klasse.EIGENTUEMER, ["ok"])
    assert lauf(frames, False) == (Klasse.UNBEKANNT, [])
    # Ohne Raute gilt die Eingabe nach einer Pause; zu kurze verfaellt, ohne einen Versuch zu kosten
    monkeypatch.setattr("telefon_agent.pipeline.PIN_ENDE_SEKUNDEN", 0.0)
    for pin, soll in (("4711", (Klasse.EIGENTUEMER, ["ok"])), ("471", (Klasse.UNBEKANNT, []))):
        ereignisse = [InputDTMFFrame(button=KeypadEntry(z)) for z in pin]
        stille = InputAudioRawFrame(audio=bytes(640), sample_rate=RATE, num_channels=1)
        assert lauf(ereignisse + [stille], False) == soll
    monkeypatch.undo()
    # Kommen Tasten als Ereignis, zaehlt der Ton nicht zusaetzlich
    assert lauf([InputDTMFFrame(button=KeypadEntry.ONE)] + frames, True) == (Klasse.UNBEKANNT, [])


def test_pin_sperre_ueber_mehrere_anrufe(tmp_path):
    from telefon_agent.kern.gespraech import pin_taste

    sperre = PinSperre()

    def anruf(pin):
        s, _, _ = sitzung(tmp_path, Klasse.KONTAKT)
        s.pin_sperre = sperre
        return [pin_taste(s, z) for z in pin][-1]

    for _ in range(PinSperre.MAX_FEHLER - 1):
        assert anruf("0000#") == "falsch"
    assert anruf("4711#") == "ok"  # setzt die Zaehlung zurueck
    for _ in range(PinSperre.MAX_FEHLER):
        anruf("0000#")
    assert anruf("4711#") == "gesperrt"
    sperre._fehler = [t - PinSperre.DAUER_SEKUNDEN for t in sperre._fehler]
    assert anruf("4711#") == "ok"
