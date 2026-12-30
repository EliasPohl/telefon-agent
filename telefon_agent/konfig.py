"""Konfiguration nur aus Umgebungsvariablen (in ROFL: verschluesselte Secrets).

Keine lokalen Pfade, keine Oberflaeche. Jede Einstellung hat einen sicheren Standard.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _liste(name: str) -> list[str]:
    roh = os.getenv(name, "")
    return [teil.strip() for teil in roh.split(",") if teil.strip()]


def _zahl(name: str, standard: int) -> int:
    try:
        return int(os.getenv(name, str(standard)))
    except ValueError:
        return standard


def _kommazahl(name: str, standard: float) -> float:
    try:
        wert = float(os.getenv(name, "").strip().replace(",", ".") or standard)
    except ValueError:
        return standard
    return wert if 0 <= wert < float("inf") else standard  # "nan" oder negativ wuerde die Grenze sonst still abschalten


@dataclass(frozen=True)
class Konfig:
    # Oeffentliche Adresse hinter dem ROFL-Proxy, z. B. p8080.m123.test-proxy-b.rofl.app.
    # Optional: leer = aus dem Host-Header der Anfrage.
    oeffentlicher_host: str = ""
    port: int = 8080

    # Gehirn
    anthropic_api_key: str = ""
    modell: str = "claude-haiku-5-5"

    # Spracherkennung / Sprachausgabe (austauschbar)
    stt_anbieter: str = "deepgram"  # deepgram | whisper (lokal)
    tts_anbieter: str = "pocket"  # pocket (lokal, kostenlos) | deepgram | qwen3 (Platzhalter)
    deepgram_api_key: str = ""
    deepgram_host: str = "api.eu.deepgram.com"  # EU-Endpunkt; US: api.deepgram.com
    deepgram_mip_opt_out: bool = True  # Deepgram nutzt Anrufe sonst zum Trainieren (Model Improvement Program)
    tts_stimme: str = ""
    tts_referenz_wav: str = ""  # Pfad, fuer pocket/qwen3

    # Telefonie: sip (beliebiger SIP-Anbieter, Standard) | twilio
    telefonie_anbieter: str = "sip"
    sip_server: str = ""
    sip_port: int = 5060
    sip_benutzer: str = ""
    sip_passwort: str = ""
    sip_nummer: str = ""  # eigene Rufnummer, nur fuer die Anzeige als Absender
    sip_stun: str = ""  # z. B. stun.anbieter.de:3478; leer = ohne STUN (nur ohne NAT)
    sip_transport: str = "udp"  # udp | tcp | tls
    sip_srtp: bool = False  # SIP_SRTP=pflicht: jeder Anruf verschluesselt (SRTP), nur zusammen mit TLS sinnvoll
    # SIP_MODUS=client: Nami meldet sich bei einem Anbieter an. server: ein Handy als Gateway meldet sich bei Nami an
    sip_modus: str = "client"
    sip_gateway_benutzer: str = ""
    sip_gateway_passwort: str = ""
    sip_server_adresse: str = ""  # Adresse, unter der das Handy Nami erreicht (Heimnetz oder Tunnel); leer = automatisch
    sip_server_port: int = 5061
    sip_erlaubte_netze: str = ""  # leer = Heimnetz-Bereiche und Tailscale (100.64.0.0/10)

    # Twilio (Media Streams ueber WebSocket), nur bei TELEFONIE_ANBIETER=twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_nummer: str = ""

    # Wer ist wer (Nummern im E.164-Format, nur als Secret setzen)
    eigentuemer_nummern: list[str] = field(default_factory=list)
    kontakt_nummern: list[str] = field(default_factory=list)
    eigentuemer_pin: str = ""  # per Telefontasten, nur als Secret setzen
    codewort: str = ""  # nur Rueckfall, siehe codewort_gesprochen
    codewort_gesprochen: bool = False  # gesprochenes Codewort laeuft durch STT und LLM
    anruf_ziele_erlaubt: list[str] = field(default_factory=list)
    max_ausgehend_pro_tag: int = 5
    # Tagesgrenze fuer unbekannte Anrufer (rund 0,5 ct je Minute): darueber Kurzmodus, ab dem Doppelten keine Annahme. 0 = aus
    max_fremdkosten_pro_tag: float = 0.25

    # S2/S3: oeffentlicher Ed25519-Schluessel der Brain-Bruecke (hex). Leer = kein Brain.
    brain_schluessel_oeffentlich: str = ""

    # Verwaltung (z. B. Brain/Jarvis loest ausgehenden Anruf aus)
    verwaltung_token: str = ""

    # Schluessel: rofl (in der Enklave) | lokal (Entwicklung)
    schluessel_quelle: str = "rofl"
    lokaler_schluessel_hex: str = ""
    datenverzeichnis: str = "/daten"

    # Persona
    agent_name: str = "Nami"
    eigentuemer_name: str = "dem Anschlussinhaber"  # per EIGENTUEMER_NAME setzen
    fehlersuche: bool = False  # nur lokal: volle Fehlermeldungen (koennen Inhalte enthalten)

    @classmethod
    def aus_umgebung(cls) -> "Konfig":
        return cls(
            oeffentlicher_host=os.getenv("OEFFENTLICHER_HOST", "").removeprefix("https://").rstrip("/"),
            port=_zahl("PORT", 8080),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            modell=os.getenv("MODELL", "claude-haiku-5-5"),
            stt_anbieter=os.getenv("STT_ANBIETER", "deepgram"),
            tts_anbieter=os.getenv("TTS_ANBIETER", "pocket"),
            deepgram_api_key=os.getenv("DEEPGRAM_API_KEY", ""),
            deepgram_host=os.getenv("DEEPGRAM_HOST", "api.eu.deepgram.com"),
            deepgram_mip_opt_out=os.getenv("DEEPGRAM_MIP_OPT_OUT", "1").strip().lower() not in ("0", "nein", "false"),
            tts_stimme=os.getenv("TTS_STIMME", ""),
            tts_referenz_wav=os.getenv("TTS_REFERENZ_WAV", ""),
            telefonie_anbieter=os.getenv("TELEFONIE_ANBIETER", "").strip().lower() or "sip",
            sip_server=os.getenv("SIP_SERVER", "").strip(),
            sip_port=_zahl("SIP_PORT", 5060),
            sip_benutzer=os.getenv("SIP_BENUTZER", "").strip(),
            sip_passwort=os.getenv("SIP_PASSWORT", ""),
            sip_nummer=os.getenv("SIP_NUMMER", "").strip(),
            sip_stun=os.getenv("SIP_STUN", "").strip(),
            sip_transport=os.getenv("SIP_TRANSPORT", "udp").strip().lower() or "udp",
            sip_srtp=os.getenv("SIP_SRTP", "").strip().lower() in ("pflicht", "ja", "1", "srtp"),
            sip_modus=os.getenv("SIP_MODUS", "").strip().lower() or "client",
            sip_gateway_benutzer=os.getenv("SIP_GATEWAY_BENUTZER", "").strip(),
            sip_gateway_passwort=os.getenv("SIP_GATEWAY_PASSWORT", ""),
            sip_server_adresse=os.getenv("SIP_SERVER_ADRESSE", "").strip(),
            sip_server_port=_zahl("SIP_SERVER_PORT", 5061),
            sip_erlaubte_netze=os.getenv("SIP_ERLAUBTE_NETZE", "").strip(),
            twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
            twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
            twilio_nummer=os.getenv("TWILIO_NUMMER", ""),
            eigentuemer_nummern=_liste("EIGENTUEMER_NUMMERN"),
            kontakt_nummern=_liste("KONTAKT_NUMMERN"),
            eigentuemer_pin=os.getenv("EIGENTUEMER_PIN", "").strip(),
            codewort=os.getenv("CODEWORT", ""),
            codewort_gesprochen=os.getenv("CODEWORT_GESPROCHEN", "0") == "1",
            anruf_ziele_erlaubt=_liste("ANRUF_ZIELE_ERLAUBT"),
            max_ausgehend_pro_tag=_zahl("MAX_AUSGEHEND_PRO_TAG", 5),
            max_fremdkosten_pro_tag=_kommazahl("MAX_FREMDKOSTEN_PRO_TAG", 0.25),
            verwaltung_token=os.getenv("VERWALTUNG_TOKEN", ""),
            brain_schluessel_oeffentlich=os.getenv("BRAIN_SCHLUESSEL_OEFFENTLICH", "").strip(),
            schluessel_quelle=os.getenv("SCHLUESSEL_QUELLE", "rofl"),
            lokaler_schluessel_hex=os.getenv("LOKALER_SCHLUESSEL_HEX", ""),
            datenverzeichnis=os.getenv("DATENVERZEICHNIS", "/daten"),
            agent_name=os.getenv("AGENT_NAME", "Nami"),
            eigentuemer_name=os.getenv("EIGENTUEMER_NAME", "dem Anschlussinhaber"),
            fehlersuche=os.getenv("FEHLERSUCHE", "0") == "1",
        )

    def fehlende_pflichtwerte(self) -> list[str]:
        fehlt = []
        if not self.anthropic_api_key:
            fehlt.append("ANTHROPIC_API_KEY")
        if self.telefonie_anbieter == "twilio" and not self.twilio_auth_token:
            fehlt.append("TWILIO_AUTH_TOKEN")
        if self.telefonie_anbieter == "sip" and self.sip_modus == "server":
            fehlt += [n for n, w in (("SIP_GATEWAY_BENUTZER", self.sip_gateway_benutzer), ("SIP_GATEWAY_PASSWORT", self.sip_gateway_passwort)) if not w]
        elif self.telefonie_anbieter == "sip":
            fehlt += [n for n, w in (("SIP_SERVER", self.sip_server), ("SIP_BENUTZER", self.sip_benutzer), ("SIP_PASSWORT", self.sip_passwort)) if not w]
        if self.stt_anbieter == "deepgram" and not self.deepgram_api_key:
            fehlt.append("DEEPGRAM_API_KEY")
        if not self.verwaltung_token:
            fehlt.append("VERWALTUNG_TOKEN")
        return fehlt
