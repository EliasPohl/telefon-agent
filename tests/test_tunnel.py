import asyncio
import json
import sys
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from brain_bruecke.chain import ChainFehler, auswerten
from brain_bruecke.motor import uebersetzen
from telefon_agent.tunnel.protokoll import (
    ClientHandshake,
    EnklavenSchluessel,
    ServerHandshake,
    TunnelFehler,
)


def paar():
    enk = EnklavenSchluessel.neu()
    brain = Ed25519PrivateKey.generate()
    return enk, brain


def handshake(enk, brain, fp=None, brain_pub=None):
    server = ServerHandshake(enk, brain_pub or brain.public_key().public_bytes_raw())
    client = ClientHandshake(brain, fp or enk.fingerabdruck())
    antwort = client.antwort(server.hallo())
    s_kanal, bestaetigung = server.antwort(antwort)
    c_kanal = client.bestaetigung(bestaetigung)
    return s_kanal, c_kanal


def test_handshake_und_kanal():
    s, c = handshake(*paar())
    assert s.entpacken(c.verpacken({"a": 1})) == {"a": 1}
    assert c.entpacken(s.verpacken({"b": "ü"})) == {"b": "ü"}


def test_deterministische_schluessel():
    a = EnklavenSchluessel.aus_saatgut(b"\x01" * 32, b"\x02" * 64)
    b = EnklavenSchluessel.aus_saatgut(b"\x01" * 32, b"\x02" * 64)
    assert a.fingerabdruck() == b.fingerabdruck()
    assert a.fingerabdruck() != EnklavenSchluessel.aus_saatgut(b"\x03" * 32, b"\x02" * 64).fingerabdruck()


def test_falscher_fingerabdruck_wird_abgelehnt():
    enk, brain = paar()
    with pytest.raises(TunnelFehler):
        handshake(enk, brain, fp="00" * 32)


def test_fremdes_brain_wird_abgelehnt():
    enk, brain = paar()
    anderes = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    with pytest.raises(TunnelFehler):
        handshake(enk, brain, brain_pub=anderes)


def test_mann_in_der_mitte_mit_eigenem_schluessel_scheitert():
    enk, brain = paar()
    falsch = EnklavenSchluessel.neu()  # Angreifer-Enklave
    server = ServerHandshake(falsch, brain.public_key().public_bytes_raw())
    client = ClientHandshake(brain, enk.fingerabdruck())
    with pytest.raises(TunnelFehler):
        client.antwort(server.hallo())


def test_vertauschter_fluechtiger_schluessel_scheitert_an_bestaetigung():
    enk, brain = paar()
    server = ServerHandshake(enk, brain.public_key().public_bytes_raw())
    hallo = server.hallo()
    anderer = ServerHandshake(enk, brain.public_key().public_bytes_raw()).hallo()
    hallo_manipuliert = dict(hallo, epk_s=anderer["epk_s"])
    client = ClientHandshake(brain, enk.fingerabdruck())
    antwort = client.antwort(hallo_manipuliert)
    with pytest.raises(TunnelFehler):
        server.antwort(antwort)  # Signatur passt nicht zum echten Protokoll


def test_wiederholung_und_manipulation_erkannt():
    s, c = handshake(*paar())
    r1 = c.verpacken({"n": 1})
    assert s.entpacken(r1) == {"n": 1}
    with pytest.raises(TunnelFehler):
        s.entpacken(r1)  # Wiederholung
    r2 = c.verpacken({"n": 2})
    kaputt = r2[:-4] + ("AAAA" if r2[-4:] != "AAAA" else "BBBB")
    with pytest.raises(TunnelFehler):
        s.entpacken(kaputt)


# --- Chain -----------------------------------------------------------------------

def test_chain_auswertung():
    daten = {
        "app": {"policy": {"enclaves": ["E1"]}},
        "replicas": [{"metadata": {"net.oasis.app.tunnel_fp": "ABCD"}}, {"metadata": {}}],
    }
    assert auswerten(daten, ["E1", "E0"]).fingerabdruecke == {"abcd"}
    with pytest.raises(ChainFehler):
        auswerten({"app": {"policy": {"enclaves": ["E1", "FREMD"]}}, "replicas": []}, ["E1"])
    with pytest.raises(ChainFehler):
        auswerten({"app": {"policy": {"enclaves": ["E1"]}}, "replicas": []}, ["E1"])


# --- zweite Rechtepruefung in der Bruecke ------------------------------------------

def test_bruecke_laesst_nur_zwei_werkzeuge_zu_und_entfernt_nummern():
    name, args = uebersetzen("notiz_ablegen", {"titel": "Anruf: Max", "text": "ruf an unter +49 151 2345678 oder max@example.org"})
    assert name == "notiz_ablegen" and "projekt" not in args
    assert "2345678" not in args["text"] and "example.org" not in args["text"]
    assert uebersetzen("suche", {"frage": "Wann ist der Zahnarzt?"})[1]["modus"] == "frage"
    with pytest.raises(PermissionError):
        uebersetzen("loeschen", {"pfad": "x"})


# --- Ende zu Ende: Enklave (FastAPI) <-> Bruecke <-> Motor (MCP stdio) --------------

def test_ende_zu_ende(tmp_path):
    pytest.importorskip("mcp")
    import uvicorn

    from brain_bruecke import bruecke
    from telefon_agent.adapter.brain_tunnel import BrainTunnel
    from telefon_agent.app import Zustand, app_bauen
    from tests.test_kern import konfig
    from telefon_agent.adapter.schluessel import LokalSchluessel
    from telefon_agent.adapter.telefonie_twilio import TwilioTelefonie
    from telefon_agent.kern.notizen import Notizbuch

    enk = EnklavenSchluessel.neu()
    brain = Ed25519PrivateKey.generate()
    tunnel = BrainTunnel(enk, brain.public_key().public_bytes_raw().hex())
    z = Zustand(
        konfig=konfig(datenverzeichnis=str(tmp_path)),
        notizbuch=Notizbuch(LokalSchluessel("11" * 32).datenschluessel("n"), str(tmp_path)),
        telefonie=TwilioTelefonie("AC1", "geheim", "+1"),
        brain=tunnel,
        dienste=None,
        tunnel_fp=enk.fingerabdruck(),
    )
    server = uvicorn.Server(uvicorn.Config(app_bauen(z), port=8766, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    time.sleep(1.0)

    log = tmp_path / "motor.log"
    schl = tmp_path / "brain.key"
    schl.write_text(brain.private_bytes_raw().hex())
    e = bruecke.Einstellungen(
        adresse="ws://127.0.0.1:8766/brain/tunnel",
        app_id="",
        erwartete_enclaves=[],
        schluessel_datei=str(schl),
        motor_befehl=[sys.executable, "tests/fake_motor.py", str(log)],
        fingerabdruck_fest=enk.fingerabdruck(),
    )

    async def ablauf():
        bruecken_task = asyncio.create_task(bruecke.einmal(e, brain))
        for _ in range(100):
            if tunnel.verbunden():
                break
            await asyncio.sleep(0.05)
        assert tunnel.verbunden()
        # Aufrufe laufen in der Event-Schleife des Servers; von dort ausfuehren
        return bruecken_task

    loop = asyncio.new_event_loop()
    bruecken_task = loop.run_until_complete(ablauf())

    def im_server(coro):
        return asyncio.run_coroutine_threadsafe(coro, server_loop).result(timeout=10)

    # Event-Schleife des Servers finden (uvicorn laeuft im Thread)
    server_loop = None
    for _ in range(50):
        server_loop = getattr(server, "_loop", None) or _uvicorn_loop(server)
        if server_loop:
            break
        time.sleep(0.05)

    async def bruecke_weiterlaufen_lassen(sek):
        await asyncio.sleep(sek)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor() as ex:
        f_suche = ex.submit(im_server, tunnel.suche("Wann ist der Zahnarzt?"))
        loop.run_until_complete(bruecke_weiterlaufen_lassen(1.5))
        assert f_suche.result() == "Treffer zu: Wann ist der Zahnarzt?"
        f_notiz = ex.submit(im_server, tunnel.notiz_ablegen("Anruf: Max", "Bitte unter 0151 2345678 zurueckrufen"))
        loop.run_until_complete(bruecke_weiterlaufen_lassen(1.5))
        assert f_notiz.result() is True
        f_fremd = ex.submit(im_server, tunnel._aufruf("loeschen", {"pfad": "x"}))
        loop.run_until_complete(bruecke_weiterlaufen_lassen(0.2))
        assert f_fremd.result() is None

    eintraege = [json.loads(z) for z in log.read_text().splitlines()]
    assert [x["werkzeug"] for x in eintraege] == ["suche", "notiz_ablegen"]
    assert "2345678" not in eintraege[1]["text"] and eintraege[1]["projekt"] is None

    bruecken_task.cancel()
    try:
        loop.run_until_complete(bruecken_task)
    except BaseException:
        pass
    loop.close()
    server.should_exit = True
    t.join(timeout=5)


def _uvicorn_loop(server):
    for s in getattr(server, "servers", []) or []:
        lp = getattr(s, "_loop", None)
        if lp:
            return lp
    return None
