"""Ports: die einzigen Schnittstellen, die der Gespraechskern kennt.

Jede Plattform (ROFL, dstack, normale VM) und jeder Anbieter (Twilio, Deepgram,
Pocket TTS, Claude) ist nur ein Adapter hinter einem dieser Ports. So bleibt ein
Umzug eine Konfigurationsfrage (Bericht "Eva", Kapitel 9).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class Schluessel(Protocol):
    """Schluessel und Identitaet. In ROFL: rofl-appd, Schluessel nur im TEE."""

    def faehigkeiten(self) -> set[str]: ...

    def datenschluessel(self, zweck: str) -> bytes:
        """32 Byte, deterministisch je Zweck, nur innerhalb der attestierten App."""
        ...

    def metadaten_setzen(self, werte: dict[str, str]) -> None:
        """Veroeffentlicht Werte in der attestierten Registrierung (ROFL: Replika-Metadaten)."""
        ...


class Brain(Protocol):
    """Zugriff auf Wissen, Gedaechtnis und Auftraege (S2/S3: MCP ueber PQ-Tunnel)."""

    def verbunden(self) -> bool: ...

    async def suche(self, frage: str) -> str: ...

    async def notiz_ablegen(self, titel: str, text: str) -> bool: ...


@dataclass(frozen=True)
class Anrufinfo:
    anruf_id: str
    von: str
    an: str
    richtung: str  # "eingehend" | "ausgehend"
    anlass: str = ""
    kurz: bool = False  # Kurzmodus fuer Fremde, siehe kern/anrufschutz.py


class Telefonie(Protocol):
    """Ein- und ausgehende Anrufe. Medien per WebSocket (kein UDP noetig)."""

    def anruf_antwort(self, parameter: dict[str, str], ws_url: str) -> str:
        """Antwort auf den Webhook des Anbieters (z. B. TwiML)."""
        ...

    async def anruf_starten(self, ziel: str, ws_url: str, anlass: str) -> str: ...


class Sprachdienste(Protocol):
    """Erzeugt die Pipecat-Dienste fuer Erkennung, Modell und Ausgabe."""

    def stt(self) -> Any: ...

    def llm(self, systemanweisung: str) -> Any: ...

    def tts(self) -> Any: ...
