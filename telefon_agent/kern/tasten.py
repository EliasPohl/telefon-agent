"""Telefontasten am Klang erkennen (DTMF im Ton).

Das Handy-Gateway reicht Tasten des Mobilfunk-Anrufers nur als Ton weiter, nicht als RFC-4733-Ereignis.
Ohne diese Erkennung kaeme die PIN dort nie an, und die Toene gingen an die Spracherkennung.
Jede Taste ist ein Paar aus einem tiefen und einem hohen Ton.
"""

from __future__ import annotations

import numpy as np

TIEF = (697.0, 770.0, 852.0, 941.0)
HOCH = (1209.0, 1336.0, 1477.0)  # ohne A-D, die hat kein Telefon
TASTEN = ("123", "456", "789", "*0#")

STUECK_SEKUNDEN = 0.02
MIN_STUECKE = 2  # Taste gilt ab 40 ms Ton ...
PAUSE_STUECKE = 3  # ... und ist nach 60 ms ohne Ton losgelassen
MIN_PEGEL = 100.0  # Effektivwert (16 Bit); darunter ist es Rauschen
MIN_ANTEIL = 0.75  # so viel der Energie steckt in den zwei Toenen; bei Sprache deutlich weniger
MIN_ABSTAND = 4.0  # Vorsprung (Leistung, 6 dB) vor dem naechsten Ton derselben Gruppe
MAX_SCHIEFLAGE = 16.0  # die zwei Toene duerfen hoechstens 12 dB auseinanderliegen


class Tastenerkennung:
    """Bekommt fortlaufend 16-bit-PCM (mono), liefert neue Tasten und den Ton ohne die Tastentoene."""

    def __init__(self, rate: int):
        self.rate = rate
        self.laenge = int(rate * STUECK_SEKUNDEN)
        t = np.arange(self.laenge) / rate
        self._wellen = np.exp(-2j * np.pi * np.outer(TIEF + HOCH, t))
        self._verlauf = np.zeros(self.laenge)
        self._kandidat: str | None = None
        self._anzahl = 0
        self._pause = 0
        self._gemeldet = False

    def _taste(self, x: np.ndarray) -> str | None:
        energie = float(x @ x)
        if energie < MIN_PEGEL**2 * self.laenge:
            return None
        # Leistung je Ton, so skaliert, dass ein reiner Ton seine eigene Energie ergibt
        p = 2 * np.abs(self._wellen @ x) ** 2 / self.laenge
        tief, hoch = p[:4], p[4:]
        i, j = int(tief.argmax()), int(hoch.argmax())
        a, b = float(tief[i]), float(hoch[j])
        if a + b < MIN_ANTEIL * energie or max(a, b) > MAX_SCHIEFLAGE * min(a, b):
            return None
        if a < MIN_ABSTAND * np.partition(tief, -2)[-2] or b < MIN_ABSTAND * np.partition(hoch, -2)[-2]:
            return None
        return TASTEN[i][j]

    def _weiter(self, taste: str | None) -> str | None:
        if taste is None:
            self._pause += 1
            if self._pause >= PAUSE_STUECKE:
                self._kandidat, self._anzahl, self._gemeldet = None, 0, False
            return None
        self._pause = 0
        if taste != self._kandidat:
            self._kandidat, self._anzahl, self._gemeldet = taste, 0, False
        self._anzahl += 1
        if self._anzahl >= MIN_STUECKE and not self._gemeldet:
            self._gemeldet = True
            return taste
        return None

    def verarbeiten(self, ton: bytes) -> tuple[list[str], bytes]:
        x = np.frombuffer(ton, dtype=np.int16)
        aus = x.copy()
        tasten = []
        for anfang in range(0, len(x), self.laenge):
            stueck = x[anfang : anfang + self.laenge]
            self._verlauf = np.concatenate([self._verlauf, stueck])[-self.laenge :]
            taste = self._taste(self._verlauf)
            if taste is not None:
                aus[anfang : anfang + self.laenge] = 0  # die PIN soll auch als Ton nicht zur Spracherkennung
            neu = self._weiter(taste)
            if neu:
                tasten.append(neu)
        return tasten, aus.tobytes()
