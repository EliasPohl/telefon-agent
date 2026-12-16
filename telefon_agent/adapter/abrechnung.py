"""Echte Zahlen von den Anbietern holen: Kosten, Guthaben, Gratis-Rest.

Nur lesende Aufrufe, nur Betraege. Schluessel kommen aus der Umgebung und tauchen nie in
Ergebnissen, Fehlern oder Logs auf. Jeder Anbieter ist optional: fehlt ein Schluessel,
steht im Ergebnis "nicht_eingerichtet", scheitert ein Aufruf, nur der HTTP-Status.

  Claude API   GET /v1/organizations/cost_report        (nur Admin-Schluessel)
  Deepgram     GET /v1/projects, /v1/projects/{id}/balances
  Twilio       GET /2010-04-01/Accounts/{sid}/Balance.json, Usage/Records/ThisMonth.json
  ThunderPhone GET /v1/billing                          (sk_live_-Schluessel, nur lesen)
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

ZEITLIMIT = 8
ANTHROPIC_VERSION = "2023-06-01"
KENNUNG = "telefon-agent-kosten/1.0"


@dataclass(frozen=True)
class Zugaenge:
    anthropic_schluessel: str = ""  # nur Admin-Schluessel (sk-ant-admin01-...)
    anthropic_guthaben: str = ""  # optional "72.00@2026-12-15": Stand laut Konsole und Datum
    deepgram_schluessel: str = ""
    deepgram_projekt: str = ""  # optional, sonst das erste Projekt des Schluessels
    twilio_sid: str = ""
    twilio_token: str = ""
    twilio_nummer: str = ""
    thunderphone_schluessel: str = ""
    rofl_netz: str = "testnet"

    @classmethod
    def aus_umgebung(cls, env: dict | None = None) -> "Zugaenge":
        e = os.environ if env is None else env
        # Nur Admin-Schluessel duerfen den Kostenbericht lesen (persoenlicher sk-ant-usr... gab am 16.12. HTTP 401).
        anthropic = e.get("ANTHROPIC_ADMIN_KEY", "")
        return cls(
            anthropic_schluessel=anthropic,
            anthropic_guthaben=e.get("ANTHROPIC_GUTHABEN", ""),
            # Eigener Schluessel mit Admin-Rolle nur fuers Guthaben; sonst der normale.
            deepgram_schluessel=e.get("DEEPGRAM_ABRECHNUNG_KEY", "") or e.get("DEEPGRAM_API_KEY", ""),
            deepgram_projekt=e.get("DEEPGRAM_PROJEKT", ""),
            twilio_sid=e.get("TWILIO_ACCOUNT_SID", ""),
            twilio_token=e.get("TWILIO_AUTH_TOKEN", ""),
            twilio_nummer=e.get("TWILIO_NUMMER", ""),
            thunderphone_schluessel=e.get("THUNDERPHONE_API_KEY", ""),
            rofl_netz=e.get("ROFL_NETZ", "testnet"),
        )


class Abruffehler(RuntimeError):
    """Nur Status oder Fehlerart, nie Antworttext (koennte Schluesselteile spiegeln)."""


def _holen(url: str, kopf: dict) -> dict:
    anfrage = urllib.request.Request(url, headers={"User-Agent": KENNUNG, "Accept": "application/json", **kopf})
    try:
        with urllib.request.urlopen(anfrage, timeout=ZEITLIMIT) as r:
            return json.load(r)
    except urllib.error.HTTPError as f:
        raise Abruffehler(f"HTTP {f.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as f:
        raise Abruffehler(type(f).__name__) from None
    except ValueError:
        raise Abruffehler("keine JSON-Antwort") from None


# Was bei fehlender Berechtigung zu tun ist (401/403 = Schluessel darf die Abrechnung nicht lesen).
RECHTE_HINWEIS = {
    "anthropic": "Braucht einen Admin-Schluessel (ANTHROPIC_ADMIN_KEY, Console -> Settings -> Admin keys; "
                 "dafuer muss das Konto eine Organisation sein).",
    "deepgram": "Braucht einen Deepgram-Schluessel mit Rolle Admin oder Owner (DEEPGRAM_ABRECHNUNG_KEY), "
                "der normale Schluessel darf das Guthaben nicht lesen.",
    "twilio": "Account SID und Auth Token pruefen.",
    "thunderphone": "THUNDERPHONE_API_KEY (sk_live_...) pruefen.",
}


def _fehler(dienst: str, f: Exception) -> dict:
    text = str(f)
    hinweis = RECHTE_HINWEIS.get(dienst) if text in ("HTTP 401", "HTTP 403") else None
    return _ergebnis("fehler", fehler=text, hinweis=hinweis)


def _ergebnis(quelle: str, **werte) -> dict:
    return {"quelle": quelle, "abgerufen": int(time.time()), **{k: v for k, v in werte.items() if v is not None}}


def _monatsanfang(jetzt: datetime) -> datetime:
    return jetzt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# --- Claude API ---------------------------------------------------------------

def anthropic_kosten_seit(schluessel: str, seit: datetime, bis: datetime, holen=_holen) -> float:
    """Summe der Kosten in USD (die API liefert Cent als Dezimaltext, Tageseimer)."""
    summe_cent = 0.0
    seite = ""
    for _ in range(12):  # hoechstens 12 Seiten zu 31 Tagen
        q = {
            "starting_at": seit.strftime("%Y-%m-%dT00:00:00Z"),
            "ending_at": bis.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bucket_width": "1d",
            "limit": "31",
        }
        if seite:
            q["page"] = seite
        daten = holen(
            "https://api.anthropic.com/v1/organizations/cost_report?" + urllib.parse.urlencode(q),
            {"x-api-key": schluessel, "anthropic-version": ANTHROPIC_VERSION},
        )
        for eimer in daten.get("data", []):
            for r in eimer.get("results", []):
                summe_cent += float(r.get("amount") or 0)
        if not daten.get("has_more"):
            break
        seite = daten.get("next_page") or ""
    return round(summe_cent / 100, 4)


def guthaben_stand(text: str) -> tuple[float, datetime] | None:
    """'72.00@2026-12-15' -> (72.0, Datum). Falsches Format -> None."""
    try:
        betrag, tag = text.split("@", 1)
        return float(betrag.replace(",", ".")), datetime.strptime(tag.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def anthropic(z: Zugaenge, jetzt: datetime, holen=_holen) -> dict:
    if not z.anthropic_schluessel:
        return _ergebnis("nicht_eingerichtet", hinweis="Ohne ANTHROPIC_ADMIN_KEY zaehlen nur die eigenen Gespraeche. " + RECHTE_HINWEIS["anthropic"])
    try:
        monat = anthropic_kosten_seit(z.anthropic_schluessel, _monatsanfang(jetzt), jetzt, holen)
        rest = None
        stand = guthaben_stand(z.anthropic_guthaben) if z.anthropic_guthaben else None
        if stand:
            rest = round(stand[0] - anthropic_kosten_seit(z.anthropic_schluessel, stand[1], jetzt, holen), 2)
        return _ergebnis("api", waehrung="USD", monat=monat, guthaben=rest,
                         hinweis="Kosten des ganzen Kontos (auch Jarvis), der laufende Tag fehlt noch.")
    except Abruffehler as f:
        return _fehler("anthropic", f)


# --- Deepgram -------------------------------------------------------------------

def deepgram(z: Zugaenge, jetzt: datetime, holen=_holen) -> dict:
    if not z.deepgram_schluessel:
        return _ergebnis("nicht_eingerichtet")
    kopf = {"Authorization": f"Token {z.deepgram_schluessel}"}
    try:
        projekt = z.deepgram_projekt
        if not projekt:
            projekte = holen("https://api.deepgram.com/v1/projects", kopf).get("projects") or []
            if not projekte:
                return _ergebnis("fehler", fehler="kein Projekt")
            projekt = projekte[0]["project_id"]
        teile = holen(f"https://api.deepgram.com/v1/projects/{urllib.parse.quote(projekt)}/balances", kopf).get("balances") or []
        rest = sum(float(b.get("amount") or 0) for b in teile if str(b.get("units", "usd")).lower() == "usd")
        return _ergebnis("api", waehrung="USD", guthaben=round(rest, 4),
                         hinweis="Guthaben = verbleibendes Start-/Gratisguthaben.")
    except Abruffehler as f:
        return _fehler("deepgram", f)


# --- Twilio ---------------------------------------------------------------------

def twilio(z: Zugaenge, jetzt: datetime, holen=_holen) -> dict:
    if not (z.twilio_sid and z.twilio_token):
        return _ergebnis("nicht_eingerichtet")
    basis = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(z.twilio_sid)}"
    kopf = {"Authorization": "Basic " + base64.b64encode(f"{z.twilio_sid}:{z.twilio_token}".encode()).decode()}
    try:
        b = holen(f"{basis}/Balance.json", kopf)
        u = holen(f"{basis}/Usage/Records/ThisMonth.json?Category=totalprice", kopf).get("usage_records") or []
        monat = round(sum(float(r.get("price") or 0) for r in u), 4)
        return _ergebnis("api", waehrung=(b.get("currency") or "USD").upper(), guthaben=float(b.get("balance") or 0), monat=monat)
    except Abruffehler as f:
        return _fehler("twilio", f)


# --- ThunderPhone -----------------------------------------------------------------

def thunderphone(z: Zugaenge, jetzt: datetime, holen=_holen) -> dict:
    if not z.thunderphone_schluessel:
        return _ergebnis("nicht_eingerichtet")
    try:
        d = holen("https://api.thunderphone.com/v1/billing", {"Authorization": f"Bearer {z.thunderphone_schluessel}"})
        d = d.get("account", d)
        gratis = d.get("test_call_budget_remaining_cents")
        return _ergebnis(
            "api",
            waehrung="USD",
            guthaben=round((d.get("balance_cents") or 0) / 100, 2),
            gratis_rest=round(gratis / 100, 2) if gratis is not None else None,
            monat=round((d.get("month_spend_cents") or 0) / 100, 2),
        )
    except Abruffehler as f:
        return _fehler("thunderphone", f)


ABRUFE = {"anthropic": anthropic, "deepgram": deepgram, "twilio": twilio, "thunderphone": thunderphone}


def alle_abrufen(z: Zugaenge, jetzt: datetime | None = None, holen=_holen) -> dict[str, dict]:
    jetzt = jetzt or datetime.now(timezone.utc)
    return {name: f(z, jetzt, holen) for name, f in ABRUFE.items()}


class Kostenstelle:
    """Verbindet Kostenbuch, Anbieter-Abrufe und konten.json; Anbieter hoechstens alle 10 Minuten fragen."""

    PUFFER_SEKUNDEN = 600

    def __init__(self, kostenbuch, zugaenge: Zugaenge, konten: dict | None = None, holen=_holen):
        from ..kern.kostenuebersicht import konten_laden

        self.kostenbuch = kostenbuch
        self.zugaenge = zugaenge
        self.konten = konten or konten_laden()
        self._holen = holen
        self._puffer: tuple[float, dict] | None = None

    def anbieter(self, frisch: bool = False) -> dict:
        if not frisch and self._puffer and time.time() - self._puffer[0] < self.PUFFER_SEKUNDEN:
            return self._puffer[1]
        werte = alle_abrufen(self.zugaenge, holen=self._holen)
        self._puffer = (time.time(), werte)
        return werte

    def bericht(self, frisch: bool = False) -> dict:
        from ..kern.kostenuebersicht import uebersicht

        umgebung = {"rofl_netz": self.zugaenge.rofl_netz, "twilio_nummer": self.zugaenge.twilio_nummer}
        return uebersicht(self.kostenbuch.eintraege() if self.kostenbuch else [], self.anbieter(frisch), self.konten, umgebung)
