"""Kleiner SIP-Registrar fuer SIP_MODUS=server: ein Handy als Gateway meldet sich direkt bei Nami an.

Nur TLS, nur aus erlaubten Netzen (Heimnetz, Tunnel), Anmeldung per Digest (Benutzer und Passwort).
Genau zwei Konten: das Gateway (SIP_GATEWAY_BENUTZER) und Namis eigener SIP-Teil ("nami", Passwort
zufaellig je Start, nur von der eigenen Adresse). Der Registrar verbindet nur diese beiden: Was vom
Gateway kommt, geht an Nami, und umgekehrt. Er bleibt per Record-Route im Dialog, weil das Gateway
nur ueber seine TLS-Verbindung erreichbar ist. Der Ton laeuft direkt (RTP/SRTP ueber UDP) zwischen
Handy und Nami, im Heimnetz oder durch den Tunnel.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import ipaddress
import os
import re
import secrets
import ssl
import time

from loguru import logger

INTERN = "nami"
REALM = "nami"
NONCE_SEKUNDEN = 300
ANMELDE_DAUER = 60  # s; kurz, damit die Gateway-App bald merkt, wenn Nami weg ist, und das Handy dann normal klingelt
MAX_NACHRICHT = 64 * 1024  # Schutz gegen riesige Nachrichten

# Heimnetz, Tailscale (100.64.0.0/10, fd7a:115c:a1e0::/48) und die eigene Maschine
STANDARD_NETZE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "fc00::/7", "::1/128")


def netze_lesen(text: str) -> list:
    teile = [t.strip() for t in (text or "").split(",") if t.strip()] or list(STANDARD_NETZE)
    return [ipaddress.ip_network(t, strict=False) for t in teile]


def erlaubt(adresse: str, netze: list) -> bool:
    try:
        ip = ipaddress.ip_address(adresse.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in netz for netz in netze if netz.version == ip.version)


def kopf(nachricht: str, name: str, kurz: str = "") -> str:
    for n in (name, kurz):
        if n and (treffer := re.search(rf"^{n}\s*:\s*(.*)$", nachricht, re.MULTILINE | re.IGNORECASE)):
            return treffer.group(1).strip()
    return ""


def benutzer(uri: str) -> str:
    treffer = re.search(r"sips?:([^@;>]+)@", uri)
    return treffer.group(1) if treffer else ""


def sdp_umschreiben(text: str, ip: str) -> str:
    """Setzt die Ton-Adresse (c=) im SDP auf die Adresse, von der das Handy wirklich kommt.
    Das Handy meldet sonst seine WLAN-Adresse, obwohl es Nami nur ueber den Tunnel erreicht."""
    kopfteil, trenner, rumpf = text.partition("\r\n\r\n")
    neu = re.sub(r"(?m)^c=IN IP4 \S+", f"c=IN IP4 {ip}", rumpf)
    if not ip or "." not in ip or neu == rumpf:
        return text
    kopfteil = re.sub(r"(?mi)^(Content-Length|l)\s*:\s*\d+", f"Content-Length: {len(neu.encode())}", kopfteil)
    return kopfteil + trenner + neu


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()  # noqa: S324 - SIP-Digest schreibt MD5 vor


def digest_antwort(user: str, passwort: str, methode: str, uri: str, nonce: str, nc: str = "", cnonce: str = "", qop: str = "") -> str:
    ha1 = _md5(f"{user}:{REALM}:{passwort}")
    ha2 = _md5(f"{methode}:{uri}")
    if qop:
        return _md5(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")
    return _md5(f"{ha1}:{nonce}:{ha2}")


def zertifikat_erzeugen(adressen: list[str], verzeichnis: str) -> tuple[str, str]:
    """Selbstsigniertes Zertifikat fuer die angegebenen IP-Adressen (fuer die App: "Vertrauenswuerdige Zertifikate")."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    schluessel = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nami SIP")])
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    sans = [x509.IPAddress(ipaddress.ip_address(a)) for a in dict.fromkeys(adressen)]
    zert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(jetzt - datetime.timedelta(minutes=5))
        .not_valid_after(jetzt + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(schluessel, hashes.SHA256())
    )
    os.makedirs(verzeichnis, exist_ok=True)
    zert_datei, schluessel_datei = os.path.join(verzeichnis, "sip-zertifikat.pem"), os.path.join(verzeichnis, "sip-schluessel.pem")
    with open(zert_datei, "wb") as f:
        f.write(zert.public_bytes(serialization.Encoding.PEM))
    with open(schluessel_datei, "wb") as f:
        f.write(schluessel.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return zert_datei, schluessel_datei


def zertifikat_bereit(adressen: list[str], verzeichnis: str) -> tuple[str, str]:
    """Nimmt das vorhandene Zertifikat, wenn es alle Adressen abdeckt; sonst ein neues (dann in der App neu eintragen)."""
    from cryptography import x509

    zert_datei, schluessel_datei = os.path.join(verzeichnis, "sip-zertifikat.pem"), os.path.join(verzeichnis, "sip-schluessel.pem")
    if os.path.exists(zert_datei) and os.path.exists(schluessel_datei):
        with open(zert_datei, "rb") as f:
            zert = x509.load_pem_x509_certificate(f.read())
        vorhanden = {str(a) for a in zert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}
        if set(adressen) <= vorhanden:
            return zert_datei, schluessel_datei
        logger.warning("SIP-Zertifikat passt nicht mehr zu den Adressen, erzeuge ein neues (in der Gateway-App neu eintragen)")
    return zertifikat_erzeugen(adressen, verzeichnis)


def fingerabdruck(zert_datei: str) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    with open(zert_datei, "rb") as f:
        zert = x509.load_pem_x509_certificate(f.read())
    return zert.fingerprint(hashes.SHA256()).hex(":").upper()


class Registrar:
    def __init__(self, adresse: str, port: int, gateway_benutzer: str, gateway_passwort: str, netze: list, intern_passwort: str | None = None):
        self.adresse, self.port = adresse, port
        self.netze = netze
        self.konten = {gateway_benutzer: gateway_passwort, INTERN: intern_passwort or secrets.token_urlsafe(24)}
        self.gateway_benutzer = gateway_benutzer
        self.bindungen: dict[str, asyncio.StreamWriter] = {}  # Benutzer -> TLS-Verbindung
        self.kontakte: dict[str, str] = {}  # Benutzer -> angemeldete Contact-URI
        self.nonces: dict[str, float] = {}
        self.absender: dict[str, asyncio.StreamWriter] = {}  # Via-Branch -> Absender der Anfrage
        self.abgewiesen = 0  # Verbindungen aus fremden Netzen (nur Zahl, keine Adressen)
        self.server: asyncio.base_events.Server | None = None
        self.offen: set[asyncio.StreamWriter] = set()

    @property
    def intern_passwort(self) -> str:
        return self.konten[INTERN]

    @property
    def gateway_angemeldet(self) -> bool:
        return self.gateway_benutzer in self.bindungen

    async def starten(self, zert_datei: str, schluessel_datei: str) -> None:
        kontext = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        kontext.minimum_version = ssl.TLSVersion.TLSv1_2
        kontext.load_cert_chain(zert_datei, schluessel_datei)
        self.server = await asyncio.start_server(self._verbindung, self.adresse, self.port, ssl=kontext)

    async def stoppen(self) -> None:
        if self.server:
            self.server.close()
            for w in list(self.offen):
                w.transport.abort()  # TLS-Abschied nicht abwarten
            await asyncio.wait_for(self.server.wait_closed(), 5)

    async def _verbindung(self, leser: asyncio.StreamReader, schreiber: asyncio.StreamWriter) -> None:
        peer = (schreiber.get_extra_info("peername") or ("",))[0]
        if not erlaubt(peer, self.netze):
            self.abgewiesen += 1
            logger.warning("SIP-Verbindung aus nicht erlaubtem Netz abgewiesen")
            schreiber.close()
            return
        self.offen.add(schreiber)
        try:
            while True:
                roh = await leser.readuntil(b"\r\n\r\n")
                if len(roh) > MAX_NACHRICHT:
                    break
                text = roh.decode(errors="replace")
                laenge = int(kopf(text, "Content-Length", "l") or 0)
                if laenge > MAX_NACHRICHT:
                    break
                if laenge:
                    text += (await leser.readexactly(laenge)).decode(errors="replace")
                self._behandeln(text, schreiber, peer)
                await schreiber.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, ValueError, ssl.SSLError):
            pass
        finally:
            for name, w in list(self.bindungen.items()):
                if w is schreiber:
                    del self.bindungen[name]
            self.offen.discard(schreiber)
            schreiber.close()

    def _behandeln(self, text: str, von: asyncio.StreamWriter, peer: str) -> None:
        if not text.strip():
            return  # Keep-alive
        erste = text.split("\r\n", 1)[0]
        if erste.startswith("SIP/2.0"):
            self._antwort(self._vom_gateway_umschreiben(text, von))
        elif erste.startswith("REGISTER"):
            self._register(text, erste, von, peer)
        elif von in self.bindungen.values():
            self._weiterleiten(self._vom_gateway_umschreiben(text, von), erste, von)
        elif not erste.startswith("ACK"):
            self._antworten(text, von, "403 Forbidden")

    def _antworten(self, anfrage: str, an: asyncio.StreamWriter, status: str, extra: str = "") -> None:
        zeilen = [f"SIP/2.0 {status}"]
        for name in ("Via", "From", "To", "Call-ID", "CSeq"):
            for wert in re.findall(rf"^{name}\s*:\s*(.*)$", anfrage, re.MULTILINE | re.IGNORECASE):
                zeilen.append(f"{name}: {wert.strip()}")
        an.write(("\r\n".join(zeilen) + "\r\n" + extra + "Content-Length: 0\r\n\r\n").encode())

    def _register(self, text: str, erste: str, von: asyncio.StreamWriter, peer: str) -> None:
        name = benutzer(kopf(text, "To", "t"))
        if name not in self.konten or (name == INTERN and peer not in (self.adresse, "127.0.0.1", "::1")):
            self._antworten(text, von, "403 Forbidden")
            return
        if not self._digest_ok(text, erste.split(" ")[1], name):
            nonce = secrets.token_hex(16)
            self.nonces = {n: t for n, t in self.nonces.items() if time.monotonic() - t < NONCE_SEKUNDEN}
            self.nonces[nonce] = time.monotonic()
            self._antworten(text, von, "401 Unauthorized", f'WWW-Authenticate: Digest realm="{REALM}", nonce="{nonce}", algorithm=MD5, qop="auth"\r\n')
            return
        abmelden = kopf(text, "Expires") == "0" or "expires=0" in kopf(text, "Contact", "m").replace(" ", "")
        if abmelden:
            self.bindungen.pop(name, None)
        else:
            alt = self.bindungen.get(name)
            if alt is not None and alt is not von:
                alt.close()  # genau ein Geraet je Konto: die neue Anmeldung ersetzt die alte
            self.bindungen[name] = von
            if kontakt := re.search(r"<([^>]+)>", kopf(text, "Contact", "m")):
                self.kontakte[name] = kontakt.group(1)
            logger.info(f"SIP-Konto angemeldet: {'Gateway' if name == self.gateway_benutzer else 'Nami'}")
        self._antworten(text, von, "200 OK", f"Contact: {kopf(text, 'Contact', 'm')};expires={0 if abmelden else ANMELDE_DAUER}\r\n")

    def _digest_ok(self, text: str, uri_zeile: str, name: str) -> bool:
        auth = kopf(text, "Authorization")
        if not auth.lower().startswith("digest"):
            return False
        felder = dict(re.findall(r'(\w+)="?([^",]*)"?', auth))
        nonce = felder.get("nonce", "")
        if felder.get("username") != name or nonce not in self.nonces or time.monotonic() - self.nonces[nonce] > NONCE_SEKUNDEN:
            return False
        erwartet = digest_antwort(name, self.konten[name], "REGISTER", felder.get("uri", uri_zeile), nonce,
                                  felder.get("nc", ""), felder.get("cnonce", ""), felder.get("qop", ""))
        if not secrets.compare_digest(erwartet, felder.get("response", "")):
            return False
        del self.nonces[nonce]  # jeder Nonce nur einmal
        return True

    def _vom_gateway_umschreiben(self, text: str, von: asyncio.StreamWriter) -> str:
        if von is not self.bindungen.get(self.gateway_benutzer) or von is self.bindungen.get(INTERN):
            return text
        return sdp_umschreiben(text, (von.get_extra_info("peername") or ("",))[0])

    def _weiterleiten(self, text: str, erste: str, von: asyncio.StreamWriter) -> None:
        # Nur zwei Teilnehmer. Im Dialog zeigt die Request-URI auf den Contact des Ziels,
        # ein neuer Anruf geht an die jeweils andere Seite.
        vom_gateway = von is self.bindungen.get(self.gateway_benutzer)
        if ";tag=" in kopf(text, "To", "t"):
            ziel_name = INTERN if benutzer(erste.split(" ")[1]) == INTERN else self.gateway_benutzer
        elif vom_gateway and von is self.bindungen.get(INTERN):  # beide auf einer Verbindung (nur im Test)
            ziel_name = self.gateway_benutzer if benutzer(kopf(text, "From", "f")) == INTERN else INTERN
        else:
            ziel_name = INTERN if vom_gateway else self.gateway_benutzer
        ziel = self.bindungen.get(ziel_name)
        if ziel is None:
            if not erste.startswith("ACK"):
                self._antworten(text, von, "480 Temporarily Unavailable")
            return
        zweig = f"z9hG4bK{secrets.token_hex(8)}"
        self.absender[zweig] = von
        if len(self.absender) > 1000:  # alte Eintraege nicht endlos sammeln
            for alt in list(self.absender)[:500]:
                del self.absender[alt]
        text = re.sub(r"^Route\s*:[^\r\n]*\r\n", "", text, flags=re.MULTILINE | re.IGNORECASE)
        if ";tag=" not in kopf(text, "To", "t") and ziel_name in self.kontakte:
            # Neuer Anruf: an die angemeldete Adresse des Ziels richten (sonst kennt es den Empfaenger nicht)
            methode = erste.split(" ", 1)[0]
            text = f"{methode} {self.kontakte[ziel_name]} SIP/2.0" + text[len(erste):]
        zusatz = f"Via: SIP/2.0/TLS {self.adresse}:{self.port};branch={zweig}\r\n"
        if erste.startswith("INVITE"):
            zusatz += f"Record-Route: <sip:{self.adresse}:{self.port};transport=tls;lr>\r\n"
        kopf_ende = text.index("\r\n") + 2
        ziel.write((text[:kopf_ende] + zusatz + text[kopf_ende:]).encode())

    def _antwort(self, text: str) -> None:
        treffer = re.search(r"^Via\s*:[^\r\n]*branch=(z9hG4bK[0-9a-f]+)[^\r\n]*\r\n", text, re.MULTILINE | re.IGNORECASE)
        if not treffer or treffer.group(1) not in self.absender:
            return
        ziel = self.absender[treffer.group(1)]
        if not ziel.is_closing():
            ziel.write((text[: treffer.start()] + text[treffer.end() :]).encode())
