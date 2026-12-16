"""Winzige SIP-Gegenstelle fuer Tests: Registrar und zustandsloser Proxy ueber UDP, ohne Anmeldung.

Nur fuer lokale Tests (Loopback). Nimmt REGISTER an, leitet Anfragen an registrierte Konten weiter
und Antworten an den Absender der Anfrage zurueck. In-Dialog-Anfragen gehen direkt zwischen den
Endpunkten (kein Record-Route), das reicht auf einem Rechner.
"""

from __future__ import annotations

import asyncio
import re


def kopf(nachricht: str, name: str) -> str:
    treffer = re.search(rf"^{name}:\s*(.*)$", nachricht, re.MULTILINE | re.IGNORECASE)
    return treffer.group(1).strip() if treffer else ""


def benutzer(uri: str) -> str:
    treffer = re.search(r"sips?:([^@;>]+)@", uri)
    return treffer.group(1) if treffer else ""


class Gegenstelle(asyncio.DatagramProtocol):
    def __init__(self, adresse: tuple[str, int]):
        self.adresse = adresse
        self.konten: dict[str, tuple[str, int]] = {}
        self.absender: dict[str, tuple[str, int]] = {}  # Via-Branch -> wer die Anfrage geschickt hat
        self.registrierungen = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, daten: bytes, von: tuple[str, int]) -> None:
        text = daten.decode(errors="replace")
        erste = text.split("\r\n", 1)[0]
        if erste.startswith("SIP/2.0"):
            self._antwort(text)
        elif erste.startswith("REGISTER"):
            self.konten[benutzer(kopf(text, "To"))] = von
            self.registrierungen += 1
            self._antworten(text, von, "200 OK", f"Contact: {kopf(text, 'Contact')};expires=300\r\n")
        else:
            self._anfrage(text, erste, von)

    def _antworten(self, anfrage: str, an: tuple[str, int], status: str, extra: str = "") -> None:
        zeilen = [f"SIP/2.0 {status}"]
        for name in ("Via", "From", "To", "Call-ID", "CSeq"):
            for wert in re.findall(rf"^{name}:\s*(.*)$", anfrage, re.MULTILINE | re.IGNORECASE):
                zeilen.append(f"{name}: {wert.strip()}")
        antwort = "\r\n".join(zeilen) + "\r\n" + extra + "Content-Length: 0\r\n\r\n"
        self.transport.sendto(antwort.encode(), an)

    def _anfrage(self, text: str, erste: str, von: tuple[str, int]) -> None:
        ziel = self.konten.get(benutzer(erste.split(" ")[1]))
        if ziel is None:
            if not erste.startswith("ACK"):
                self._antworten(text, von, "404 Not Found")
            return
        zweig = f"z9hG4bK{abs(hash((text, von))) % 10**12}"
        self.absender[zweig] = von
        via = f"Via: SIP/2.0/UDP {self.adresse[0]}:{self.adresse[1]};branch={zweig}\r\n"
        kopf_ende = text.index("\r\n") + 2
        self.transport.sendto((text[:kopf_ende] + via + text[kopf_ende:]).encode(), ziel)

    def _antwort(self, text: str) -> None:
        # Oberste Via ist unsere: entfernen und an den urspruenglichen Absender zurueck
        treffer = re.search(r"^Via:[^\r\n]*branch=(z9hG4bK\d+)[^\r\n]*\r\n", text, re.MULTILINE | re.IGNORECASE)
        if not treffer or treffer.group(1) not in self.absender:
            return
        rest = text[: treffer.start()] + text[treffer.end() :]
        self.transport.sendto(rest.encode(), self.absender[treffer.group(1)])


async def starten(host: str = "127.0.0.1", port: int = 5070) -> Gegenstelle:
    loop = asyncio.get_running_loop()
    _transport, protokoll = await loop.create_datagram_endpoint(lambda: Gegenstelle((host, port)), local_addr=(host, port))
    return protokoll
