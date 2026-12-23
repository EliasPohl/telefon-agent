import asyncio
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from brain_bruecke.chain import ChainFehler, auswerten
from brain_bruecke.bruecke import lokale_einstellungen
from brain_bruecke.motor import passende_absaetze, treffer_auswaehlen, uebersetzen
from telefon_agent.adapter.schluessel import LokalSchluessel, tunnel_schluessel
from telefon_agent.tunnel.protokoll import (
    ClientHandshake,
    EnklavenSchluessel,
    ServerHandshake,
    TunnelFehler,
    brain_schluessel_neu,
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
    assert uebersetzen("suche", {"frage": "Wann ist der Zahnarzt?"})[1]["modus"] == "stichwort"
    with pytest.raises(PermissionError):
        uebersetzen("loeschen", {"pfad": "x"})
    with pytest.raises(PermissionError):
        uebersetzen("lies", {"pfad": "x"})  # liest nur die Bruecke selbst, nie auf Zuruf


def test_treffer_ohne_quarantaene_und_beste_absaetze():
    antwort = (
        "⟦stufe_max W⟧\n- **A: eins** · W · 2026-12-23 · pruefen · `C:\\B\\a.md`\n  Einzeiler\n"
        "- **Q** · W · 2026-12-23 · `q.md` · ⚠ QUARANTÄNE: von außen\n- **B** · W · `b.md`\n\n"
        "Regel dieses Brain: sieh erst nach (`suche`).\n- **Fett** ohne Pfad"
    )
    assert treffer_auswaehlen(antwort) == [
        {"titel": "A: eins", "pfad": "C:\\B\\a.md", "datum": "2026-12-23"},
        {"titel": "B", "pfad": "b.md", "datum": "unbekannt"},
    ]
    text = "Einleitung " * 20 + "\n\n## Offen\n\nDer Neustart-Test fehlt noch.\n\nGanz anderes."
    assert "Offen: Der Neustart-Test fehlt noch." in passende_absaetze(text, "Was ist mit dem Neustart?", 40)
    assert passende_absaetze("Wie hoch die Last ist, haengt vom PC ab.", "Wie hoch ist der Eiffelturm?") == ""
    assert passende_absaetze("Der Neustart fehlt.", "was ist mit neustart") != ""


def test_lokal_nur_mit_passendem_schluessel(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    privat, oeffentlich = brain_schluessel_neu()
    (tmp_path / "brain-tunnel.key").write_text(privat)
    env = tmp_path / ".env"
    env.write_text(f"# x=1\nLOKALER_SCHLUESSEL_HEX={'11' * 32}\nBRAIN_SCHLUESSEL_OEFFENTLICH={oeffentlich}\n")
    e = lokale_einstellungen(str(tmp_path))
    assert e.adresse.startswith("ws://127.0.0.1:")
    assert e.fingerabdruck_fest == tunnel_schluessel(LokalSchluessel("11" * 32)).fingerabdruck()
    env.write_text("BRAIN_SCHLUESSEL_OEFFENTLICH=" + "00" * 32)
    with pytest.raises(SystemExit):
        lokale_einstellungen(str(tmp_path))


# --- Ende zu Ende: Enklave (FastAPI) <-> Bruecke <-> Motor (MCP stdio) --------------

def test_ende_zu_ende(tmp_path):
    pytest.importorskip("mcp")
    import uvicorn

    from brain_bruecke import bruecke
    from telefon_agent.adapter.brain_tunnel import BrainTunnel
    from telefon_agent.adapter.schluessel import LokalSchluessel
    from telefon_agent.adapter.telefonie_twilio import TwilioTelefonie
    from telefon_agent.app import Zustand, app_bauen
    from telefon_agent.kern.notizen import Notizbuch
    from tests.test_kern import konfig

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
    log = tmp_path / "motor.log"
    schl = tmp_path / "brain.key"
    schl.write_text(brain.private_bytes_raw().hex())
    e = bruecke.Einstellungen(
        adresse="ws://127.0.0.1:8766/brain/tunnel",
        app_id="",
        erwartete_enclaves=[],
        schluessel_datei=str(schl),
        motor_befehl=[sys.executable, str(Path(__file__).parent / "fake_motor.py"), str(log)],
        fingerabdruck_fest=enk.fingerabdruck(),
    )

    async def ablauf():
        server = uvicorn.Server(uvicorn.Config(app_bauen(z), port=8766, log_level="warning"))
        server_task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        bruecken_task = asyncio.create_task(bruecke.einmal(e, brain))
        try:
            for _ in range(200):
                if tunnel.verbunden():
                    break
                await asyncio.sleep(0.05)
            assert tunnel.verbunden()
            antwort = await tunnel.suche("Wann ist der Zahnarzt?")
            assert "Der Zahnarzt ist am Montag." in antwort and "Termine" in antwort
            assert "weg" not in antwort and "titel: x" not in antwort
            assert await tunnel.notiz_ablegen("Anruf: Max", "Bitte unter 0151 2345678 zurueckrufen") is True
            assert await tunnel._aufruf("loeschen", {"pfad": "x"}) is None
        finally:
            bruecken_task.cancel()
            try:
                await bruecken_task
            except BaseException:
                pass
            server.should_exit = True
            await server_task

    asyncio.run(ablauf())
    eintraege = [json.loads(zeile) for zeile in log.read_text().splitlines()]
    assert [x["werkzeug"] for x in eintraege] == ["suche", "lies", "notiz_ablegen"]
    assert "2345678" not in eintraege[2]["text"] and eintraege[2]["projekt"] is None
