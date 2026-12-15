"""UDP-Probe per STUN (RFC 5389): Darf dieser Rechner UDP nach aussen senden und Antworten empfangen?

Wichtig vor dem Bau von Asterisk/RTP in der Enklave. Liefert nur die oeffentliche IP, keinen Port.
"""

from __future__ import annotations

import asyncio
import os
import socket
import struct

MAGIC = 0x2112A442
STUN_SERVER = ("stun.l.google.com", 19302)


def anfrage(transaktion: bytes) -> bytes:
    """Binding Request ohne Attribute."""
    return struct.pack("!HHI", 0x0001, 0, MAGIC) + transaktion


def antwort_lesen(daten: bytes, transaktion: bytes) -> str | None:
    """Gibt die oeffentliche IPv4-Adresse aus XOR-MAPPED-ADDRESS zurueck, sonst None."""
    if len(daten) < 20:
        return None
    typ, laenge, magic = struct.unpack("!HHI", daten[:8])
    if typ != 0x0101 or magic != MAGIC or daten[8:20] != transaktion:
        return None
    i = 20
    while i + 4 <= min(len(daten), 20 + laenge):
        attr, alen = struct.unpack("!HH", daten[i : i + 4])
        wert = daten[i + 4 : i + 4 + alen]
        if attr == 0x0020 and len(wert) >= 8 and wert[1] == 0x01:  # XOR-MAPPED-ADDRESS, IPv4
            ip = struct.unpack("!I", wert[4:8])[0] ^ MAGIC
            return socket.inet_ntoa(struct.pack("!I", ip))
        i += 4 + alen + (-alen % 4)
    return None


async def udp_probe(server: tuple[str, int] = STUN_SERVER, frist: float = 2.0) -> dict:
    transaktion = os.urandom(12)
    loop = asyncio.get_running_loop()
    ergebnis: asyncio.Future = loop.create_future()

    class Protokoll(asyncio.DatagramProtocol):
        def datagram_received(self, daten, _adresse):
            if not ergebnis.done():
                ergebnis.set_result(daten)

        def error_received(self, fehler):
            if not ergebnis.done():
                ergebnis.set_exception(fehler)

    transport = None
    try:
        transport, _ = await loop.create_datagram_endpoint(Protokoll, remote_addr=server, family=socket.AF_INET)
        transport.sendto(anfrage(transaktion))
        ip = antwort_lesen(await asyncio.wait_for(ergebnis, frist), transaktion)
        return {"udp_raus": ip is not None, "oeffentliche_ip": ip}
    except (OSError, asyncio.TimeoutError):
        return {"udp_raus": False, "oeffentliche_ip": None}
    finally:
        if transport is not None:
            transport.close()
