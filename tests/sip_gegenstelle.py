"""Winzige SIP-Gegenstelle fuer Tests: Registrar und zustandsloser Proxy ueber UDP oder TLS, ohne Anmeldung.

Nur fuer lokale Tests. Nimmt REGISTER an, leitet Anfragen an registrierte Konten weiter und Antworten
an den Absender der Anfrage zurueck. Bei TLS bleibt sie per Record-Route im Dialog (die Endpunkte
haben kein eigenes Zertifikat); bei UDP gehen In-Dialog-Anfragen direkt zwischen den Endpunkten.
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import re
import ssl


def kopf(nachricht: str, name: str) -> str:
    treffer = re.search(rf"^{name}:\s*(.*)$", nachricht, re.MULTILINE | re.IGNORECASE)
    return treffer.group(1).strip() if treffer else ""


def benutzer(uri: str) -> str:
    treffer = re.search(r"sips?:([^@;>]+)@", uri)
    return treffer.group(1) if treffer else ""


class Gegenstelle(asyncio.DatagramProtocol):
    def __init__(self, adresse: tuple[str, int], tls: bool = False):
        self.adresse = adresse
        self.tls = tls
        self.konten: dict[str, object] = {}  # Benutzer -> UDP-Adresse oder TLS-Verbindung (StreamWriter)
        self.absender: dict[str, object] = {}  # Via-Branch -> wer die Anfrage geschickt hat
        self.registrierungen = 0
        self.medienprofile: list[str] = []  # Profil der m=audio-Zeile je INVITE (RTP/AVP oder RTP/SAVP)
        self.transport = None

    # UDP
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, daten: bytes, von: tuple[str, int]) -> None:
        self.behandeln(daten.decode(errors="replace"), von)

    # TLS: Nachrichten aus dem Strom schneiden (Kopf bis Leerzeile, dann Content-Length)
    async def verbindung(self, leser: asyncio.StreamReader, schreiber: asyncio.StreamWriter) -> None:
        try:
            while True:
                roh = await leser.readuntil(b"\r\n\r\n")
                text = roh.decode(errors="replace")
                laenge = int(kopf(text, "Content-Length") or kopf(text, "l") or 0)
                if laenge:
                    text += (await leser.readexactly(laenge)).decode(errors="replace")
                self.behandeln(text, schreiber)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    def _senden(self, text: str, ziel) -> None:
        if isinstance(ziel, asyncio.StreamWriter):
            ziel.write(text.encode())
        else:
            self.transport.sendto(text.encode(), ziel)

    def behandeln(self, text: str, von) -> None:
        if not text.strip():
            return  # Keep-alive (CRLF)
        erste = text.split("\r\n", 1)[0]
        if erste.startswith("SIP/2.0"):
            self._antwort(text)
        elif erste.startswith("REGISTER"):
            self.konten[benutzer(kopf(text, "To"))] = von
            self.registrierungen += 1
            self._antworten(text, von, "200 OK", f"Contact: {kopf(text, 'Contact')};expires=300\r\n")
        else:
            self._anfrage(text, erste, von)

    def _antworten(self, anfrage: str, an, status: str, extra: str = "") -> None:
        zeilen = [f"SIP/2.0 {status}"]
        for name in ("Via", "From", "To", "Call-ID", "CSeq"):
            for wert in re.findall(rf"^{name}:\s*(.*)$", anfrage, re.MULTILINE | re.IGNORECASE):
                zeilen.append(f"{name}: {wert.strip()}")
        self._senden("\r\n".join(zeilen) + "\r\n" + extra + "Content-Length: 0\r\n\r\n", an)

    def _anfrage(self, text: str, erste: str, von) -> None:
        ziel = self.konten.get(benutzer(erste.split(" ")[1]))
        if ziel is None:
            if not erste.startswith("ACK"):
                self._antworten(text, von, "404 Not Found")
            return
        if erste.startswith("INVITE") and (m := re.search(r"^m=audio \S+ (\S+)", text, re.MULTILINE)):
            self.medienprofile.append(m.group(1))
        zweig = f"z9hG4bK{abs(hash((text, id(von)))) % 10**12}"
        self.absender[zweig] = von
        art = "TLS" if self.tls else "UDP"
        zusatz = f"Via: SIP/2.0/{art} {self.adresse[0]}:{self.adresse[1]};branch={zweig}\r\n"
        if self.tls:
            # Unsere eigene Route-Zeile entfernen, beim INVITE im Dialog bleiben
            text = re.sub(r"^Route:[^\r\n]*\r\n", "", text, flags=re.MULTILINE | re.IGNORECASE)
            if erste.startswith("INVITE"):
                zusatz += f"Record-Route: <sip:{self.adresse[0]}:{self.adresse[1]};transport=tls;lr>\r\n"
        kopf_ende = text.index("\r\n") + 2
        self._senden(text[:kopf_ende] + zusatz + text[kopf_ende:], ziel)

    def _antwort(self, text: str) -> None:
        # Oberste Via ist unsere: entfernen und an den urspruenglichen Absender zurueck
        treffer = re.search(r"^Via:[^\r\n]*branch=(z9hG4bK\d+)[^\r\n]*\r\n", text, re.MULTILINE | re.IGNORECASE)
        if not treffer or treffer.group(1) not in self.absender:
            return
        self._senden(text[: treffer.start()] + text[treffer.end() :], self.absender[treffer.group(1)])


def zertifikat(ip: str, verzeichnis) -> tuple[str, str]:
    """Selbstsigniertes Zertifikat fuer die IP (als CA fuer SIP_CA_FILE und als Server-Zertifikat)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    schluessel = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip)])
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    zert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(jetzt - datetime.timedelta(minutes=5))
        .not_valid_after(jetzt + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(schluessel, hashes.SHA256())
    )
    zert_datei, schluessel_datei = f"{verzeichnis}/ca.pem", f"{verzeichnis}/key.pem"
    with open(zert_datei, "wb") as f:
        f.write(zert.public_bytes(serialization.Encoding.PEM))
    with open(schluessel_datei, "wb") as f:
        f.write(schluessel.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return zert_datei, schluessel_datei


async def starten(host: str = "127.0.0.1", port: int = 5070, tls_dateien: tuple[str, str] | None = None) -> Gegenstelle:
    loop = asyncio.get_running_loop()
    if tls_dateien is None:
        _transport, protokoll = await loop.create_datagram_endpoint(lambda: Gegenstelle((host, port)), local_addr=(host, port))
        return protokoll
    protokoll = Gegenstelle((host, port), tls=True)
    kontext = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    kontext.load_cert_chain(*tls_dateien)
    protokoll.server = await asyncio.start_server(protokoll.verbindung, host, port, ssl=kontext)
    return protokoll
