"""SIP-Server-Modus: Registrar fuer das Handy-Gateway (Anmeldung, Netze, Weiterleitung)."""
import asyncio
import re
import ssl

from telefon_agent.adapter.sip_registrar import (
    INTERN,
    REALM,
    Registrar,
    digest_antwort,
    erlaubt,
    netze_lesen,
    zertifikat_bereit,
)

GW, PW = "gateway", "geheim123"


def test_netze():
    netze = netze_lesen("")
    assert erlaubt("192.168.178.20", netze) and erlaubt("100.101.1.2", netze) and erlaubt("fd7a:115c:a1e0::5", netze)
    assert not erlaubt("8.8.8.8", netze) and not erlaubt("2a00:1450::1", netze) and not erlaubt("kein-ip", netze)
    assert erlaubt("::ffff:192.168.1.5", netze)  # IPv4 in IPv6-Schreibweise
    eng = netze_lesen("100.101.1.2/32")
    assert erlaubt("100.101.1.2", eng) and not erlaubt("100.101.1.3", eng) and not erlaubt("192.168.1.5", eng)


def test_zertifikat_wird_wiederverwendet_und_bei_neuer_adresse_erneuert(tmp_path):
    a = zertifikat_bereit(["127.0.0.1"], str(tmp_path))
    inhalt = open(a[0], "rb").read()
    assert zertifikat_bereit(["127.0.0.1"], str(tmp_path)) == a and open(a[0], "rb").read() == inhalt
    zertifikat_bereit(["127.0.0.2"], str(tmp_path))
    assert open(a[0], "rb").read() != inhalt


class Endpunkt:
    """Ein SIP-Teilnehmer ueber TLS, so einfach wie moeglich."""

    def __init__(self, leser, schreiber):
        self.leser, self.schreiber = leser, schreiber

    @classmethod
    async def verbinden(cls, port, ca):
        kontext = ssl.create_default_context(cafile=ca)
        return cls(*await asyncio.open_connection("127.0.0.1", port, ssl=kontext))

    def senden(self, text: str) -> None:
        self.schreiber.write(text.encode())

    async def lesen(self) -> str:
        roh = (await asyncio.wait_for(self.leser.readuntil(b"\r\n\r\n"), 3)).decode()
        laenge = int(re.search(r"Content-Length:\s*(\d+)", roh, re.IGNORECASE).group(1))
        return roh + ((await self.leser.readexactly(laenge)).decode() if laenge else "")

    async def anmelden(self, name, passwort) -> str:
        anfrage = lambda auth="": (  # noqa: E731
            f"REGISTER sip:127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/TLS x;branch=z9hG4bK1\r\nFrom: <sip:{name}@127.0.0.1>;tag=a\r\n"
            f"To: <sip:{name}@127.0.0.1>\r\nCall-ID: r-{name}\r\nCSeq: 1 REGISTER\r\nContact: <sip:{name}@x;transport=tls>\r\n"
            f"{auth}Content-Length: 0\r\n\r\n"
        )
        self.senden(anfrage())
        antwort = await self.lesen()
        assert antwort.startswith("SIP/2.0 401")
        nonce = re.search(r'nonce="([^"]+)"', antwort).group(1)
        r = digest_antwort(name, passwort, "REGISTER", "sip:127.0.0.1", nonce, "00000001", "c1", "auth")
        self.senden(anfrage(f'Authorization: Digest username="{name}", realm="{REALM}", nonce="{nonce}", uri="sip:127.0.0.1", '
                            f'response="{r}", qop=auth, nc=00000001, cnonce="c1"\r\n'))
        return await self.lesen()


def test_anmeldung_netze_und_weiterleitung(tmp_path):
    async def ablauf():
        zert, schluessel = zertifikat_bereit(["127.0.0.1"], str(tmp_path))
        reg = Registrar("127.0.0.1", 0, GW, PW, netze_lesen(""), intern_passwort="intern")
        await reg.starten(zert, schluessel)
        port = reg.server.sockets[0].getsockname()[1]
        reg.port = port

        # Falsches Passwort: abgelehnt
        fremd = await Endpunkt.verbinden(port, zert)
        assert (await fremd.anmelden(GW, "falsch")).startswith("SIP/2.0 401")
        # Unbekanntes Konto: verboten
        fremd.senden(f"REGISTER sip:127.0.0.1 SIP/2.0\r\nVia: x\r\nFrom: <sip:wer@x>\r\nTo: <sip:wer@x>\r\nCall-ID: 1\r\nCSeq: 1 REGISTER\r\nContent-Length: 0\r\n\r\n")
        assert (await fremd.lesen()).startswith("SIP/2.0 403")
        # Ohne Anmeldung keine Anrufe
        fremd.senden("INVITE sip:nami@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/TLS x;branch=z9hG4bK2\r\nFrom: <sip:a@x>;tag=1\r\nTo: <sip:nami@x>\r\nCall-ID: 2\r\nCSeq: 1 INVITE\r\nContent-Length: 0\r\n\r\n")
        assert (await fremd.lesen()).startswith("SIP/2.0 403")

        gateway = await Endpunkt.verbinden(port, zert)
        nami = await Endpunkt.verbinden(port, zert)
        assert (await gateway.anmelden(GW, PW)).startswith("SIP/2.0 200")
        assert reg.gateway_angemeldet
        # Ohne Nami: 480
        gateway.senden("INVITE sip:gateway@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/TLS x;branch=z9hG4bK3\r\nFrom: <sip:gateway@x>;tag=1\r\nTo: <sip:gateway@x>\r\nCall-ID: 3\r\nCSeq: 1 INVITE\r\nContent-Length: 0\r\n\r\n")
        assert (await gateway.lesen()).startswith("SIP/2.0 480")
        assert (await nami.anmelden(INTERN, "intern")).startswith("SIP/2.0 200")

        # Eingehend: vom Gateway zu Nami, mit Anrufernummer in P-Asserted-Identity
        gateway.senden("INVITE sip:gateway@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/TLS x;branch=z9hG4bK4\r\nFrom: <sip:gateway@x>;tag=1\r\nTo: <sip:gateway@x>\r\n"
                       "Call-ID: 4\r\nCSeq: 1 INVITE\r\nP-Asserted-Identity: <tel:+4930123456>\r\nContent-Length: 4\r\n\r\nv=0\n")
        angekommen = await nami.lesen()
        assert angekommen.startswith("INVITE") and "P-Asserted-Identity: <tel:+4930123456>" in angekommen
        assert "Record-Route:" in angekommen and angekommen.endswith("v=0\n")
        zweig = re.search(r"branch=(z9hG4bK[0-9a-f]+)", angekommen).group(1)
        nami.senden(f"SIP/2.0 180 Ringing\r\nVia: SIP/2.0/TLS 127.0.0.1:{port};branch={zweig}\r\nVia: SIP/2.0/TLS x;branch=z9hG4bK4\r\nCall-ID: 4\r\nCSeq: 1 INVITE\r\nContent-Length: 0\r\n\r\n")
        zurueck = await gateway.lesen()
        assert zurueck.startswith("SIP/2.0 180") and zweig not in zurueck

        # Abgehend: von Nami zum Gateway, Zielnummer in X-VSA-Dial
        nami.senden("INVITE sip:gateway@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/TLS y;branch=z9hG4bK5\r\nFrom: <sip:nami@x>;tag=2\r\nTo: <sip:gateway@x>\r\n"
                    "Call-ID: 5\r\nCSeq: 1 INVITE\r\nX-VSA-Dial: +4930999\r\nContent-Length: 0\r\n\r\n")
        assert "X-VSA-Dial: +4930999" in await gateway.lesen()

        await reg.stoppen()

    asyncio.run(ablauf())


def test_fremdes_netz_wird_getrennt(tmp_path):
    async def ablauf():
        zert, schluessel = zertifikat_bereit(["127.0.0.1"], str(tmp_path))
        reg = Registrar("127.0.0.1", 0, GW, PW, netze_lesen("10.0.0.0/8"))
        await reg.starten(zert, schluessel)
        port = reg.server.sockets[0].getsockname()[1]
        try:
            e = await Endpunkt.verbinden(port, zert)
            e.senden("REGISTER sip:x SIP/2.0\r\nContent-Length: 0\r\n\r\n")
            await asyncio.wait_for(e.leser.read(), 3)  # Verbindung wird geschlossen, keine Antwort
        except (ssl.SSLError, ConnectionError, asyncio.IncompleteReadError):
            pass
        assert reg.abgewiesen == 1 and not reg.bindungen
        await reg.stoppen()

    asyncio.run(ablauf())


def test_nami_konto_nur_von_der_eigenen_adresse():
    reg = Registrar("10.1.1.1", 5061, GW, PW, netze_lesen(""))

    class W:
        geschrieben = b""

        def write(self, b):
            W.geschrieben += b

    reg._register(f"REGISTER sip:x SIP/2.0\r\nTo: <sip:{INTERN}@x>\r\nContent-Length: 0\r\n\r\n", "REGISTER sip:x SIP/2.0", W(), "192.168.1.9")
    assert W.geschrieben.startswith(b"SIP/2.0 403")


def test_sdp_umschreiben():
    from telefon_agent.adapter.sip_registrar import sdp_umschreiben
    rumpf = "v=0\r\no=- 1 1 IN IP4 192.168.1.5\r\nc=IN IP4 192.168.1.5\r\nm=audio 4000 RTP/AVP 0\r\n"
    text = f"INVITE sip:x SIP/2.0\r\nContent-Length: {len(rumpf)}\r\n\r\n" + rumpf
    neu = sdp_umschreiben(text, "100.64.0.7")
    kopf, _, r = neu.partition("\r\n\r\n")
    assert "c=IN IP4 100.64.0.7" in r and f"Content-Length: {len(r)}" in kopf
    assert sdp_umschreiben("OPTIONS sip:x SIP/2.0\r\nContent-Length: 0\r\n\r\n", "100.64.0.7").endswith("0\r\n\r\n")
