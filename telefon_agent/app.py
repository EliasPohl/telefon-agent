"""Einstieg: kleiner FastAPI-Server ohne Oberflaeche.

Routen
  GET  /gesund                  Lebenszeichen, nennt fehlende Pflicht-Secrets (keine Werte), ob UDP nach aussen geht
                                und ob SIP registriert ist
  (SIP)                         TELEFONIE_ANBIETER=sip: Nami registriert sich selbst beim SIP-Anbieter, kein Webhook
  POST /twilio/anruf            Webhook fuer eingehende Anrufe (Signatur wird geprueft)
  WS   /twilio/ws/{token}       Medienkanal, nur mit Einmal-Token (120 s gueltig)
  WS   /brain/tunnel            S2: Tunnel vom Brain (PQ-Handshake, nur der eine Brain-Schluessel)
  POST /verwaltung/anruf        Ausgehender Anruf, nur mit Verwaltungs-Token und erlaubtem Ziel
  GET  /verwaltung/nachrichten  Nachrichten lesen (entschluesselt nur in der Enklave)
  GET  /verwaltung/latenz       S1: Antwortzeiten (Median, 95. Perzentil), nur Zahlen
  GET  /verwaltung/kosten       Kosten heute/Monat/gesamt und die letzten Gespraeche, nur Zahlen
  GET  /verwaltung/kosten/dienste  Kosten je Dienst: eigene Zaehlung, echte Anbieterzahlen, Gratis-Rest, Grundgebuehren
"""

from __future__ import annotations

import asyncio
import hmac
import secrets
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel

from .adapter.brain_stub import BrainNichtVerbunden
from .adapter.abrechnung import Kostenstelle, Zugaenge
from .adapter.brain_tunnel import BrainTunnel
from .adapter.schluessel import LokalSchluessel, RoflSchluessel
from .adapter.sprachdienste import Sprachdienste
from .adapter.telefonie_sip import SipTelefonie, sip_nummer
from .adapter.telefonie_twilio import TwilioTelefonie, signatur_gueltig, twiml_ansage
from .kern.gespraech import Sitzung, ansage_text
from .kern.kosten import Kostenbuch
from .kern.anrufschutz import Anrufschutz, Lage, lage_fuer, spam_anrufe
from .kern.latenz import Latenzbuch
from .kern.notizen import Notizbuch
from .kern.rechte import Klasse, klasse_fuer, nummer_normal
from .kern.schutz import DATEN_HINWEIS
from .konfig import Konfig
from .ports import Anrufinfo, Brain
from .tunnel.protokoll import METADATEN_SCHLUESSEL, EnklavenSchluessel

TOKEN_GUELTIG_SEKUNDEN = 120  # ausgehend: Klingeln bis Annahme
UNBEKANNT_MAX_PRO_STUNDE = 3
ANONYM_MAX_PRO_STUNDE = 8  # alle unterdrueckten Nummern zusammen, darunter auch Arztpraxen und Behoerden


class AusgehenderAnruf(BaseModel):
    ziel: str
    anlass: str


def logging_einrichten() -> None:
    # ROFL-Logs liegen unverschluesselt beim Betreiber: nur Warnungen, nie Gespraechsinhalte.
    logger.remove()
    logger.add(sys.stderr, level="WARNING")


@dataclass
class Zustand:
    konfig: Konfig
    notizbuch: Notizbuch
    telefonie: TwilioTelefonie
    brain: Brain
    dienste: object
    latenzbuch: Latenzbuch | None = None
    kostenbuch: Kostenbuch | None = None
    kostenstelle: Kostenstelle | None = None
    udp: dict | None = None  # Ergebnis der STUN-Probe, einmal je Start
    sip: SipTelefonie | None = None
    aufgaben: set = field(default_factory=set)  # laufende SIP-Gespraeche (starke Referenzen)
    tunnel_fp: str = ""
    tokens: dict[str, tuple[float, Anrufinfo]] = field(default_factory=dict)
    unbekannt_zeiten: dict[str, list[float]] = field(default_factory=dict)
    ausgehend_heute: tuple[str, int] = ("", 0)

    def token_neu(self, info: Anrufinfo) -> str:
        jetzt = time.time()
        self.tokens = {t: v for t, v in self.tokens.items() if jetzt - v[0] < TOKEN_GUELTIG_SEKUNDEN}
        token = secrets.token_urlsafe(24)
        self.tokens[token] = (jetzt, info)
        return token

    def token_einloesen(self, token: str) -> Anrufinfo | None:
        eintrag = self.tokens.pop(token, None)
        if eintrag is None or time.time() - eintrag[0] >= TOKEN_GUELTIG_SEKUNDEN:
            return None
        return eintrag[1]

    def unbekannt_zu_oft(self, nummer: str) -> bool:
        jetzt = time.time()
        zeiten = [t for t in self.unbekannt_zeiten.get(nummer, []) if jetzt - t < 3600]
        zeiten.append(jetzt)
        # Alte Nummern vergessen, sonst waechst die Liste mit jeder gefaelschten Nummer
        self.unbekannt_zeiten = {n: z for n, z in self.unbekannt_zeiten.items() if jetzt - z[-1] < 3600}
        self.unbekannt_zeiten[nummer] = zeiten
        return len(zeiten) > (UNBEKANNT_MAX_PRO_STUNDE if nummer else ANONYM_MAX_PRO_STUNDE)

    def fremd_lage(self, nummer: str) -> Lage:
        """Wie Nami einen unbekannten Anrufer annimmt: normal, im Kurzmodus oder (Tagesgrenze) gar nicht."""
        if self.unbekannt_zu_oft(nummer):
            return Lage.ABLEHNEN
        kosten = self.kostenbuch.fremd_heute() if self.kostenbuch else 0.0
        lage = lage_fuer(kosten, self.konfig.max_fremdkosten_pro_tag, spam_anrufe(self.notizbuch.alle(), nummer))
        if lage is Lage.ABLEHNEN:
            logger.warning("Tagesgrenze fuer unbekannte Anrufer weit ueberschritten, Anruf abgelehnt")
        return lage

    def ausgehend_erlaubt(self) -> bool:
        heute = time.strftime("%Y-%m-%d")
        tag, anzahl = self.ausgehend_heute
        if tag != heute:
            tag, anzahl = heute, 0
        if anzahl >= self.konfig.max_ausgehend_pro_tag:
            return False
        self.ausgehend_heute = (tag, anzahl + 1)
        return True


def tunnel_schluessel(schluessel) -> EnklavenSchluessel:
    """Feste Tunnel-Schluessel aus dem Schluessel-Port (in ROFL: nur in der Enklave)."""
    return EnklavenSchluessel.aus_saatgut(
        schluessel.datenschluessel("tunnel-x25519"),
        schluessel.datenschluessel("tunnel-mlkem-1") + schluessel.datenschluessel("tunnel-mlkem-2"),
    )


def zustand_aus_konfig(k: Konfig) -> Zustand:
    schluessel = LokalSchluessel(k.lokaler_schluessel_hex) if k.schluessel_quelle == "lokal" else RoflSchluessel()
    brain: Brain = BrainNichtVerbunden()
    fp = ""
    if k.brain_schluessel_oeffentlich:
        ts = tunnel_schluessel(schluessel)
        fp = ts.fingerabdruck()
        schluessel.metadaten_setzen({METADATEN_SCHLUESSEL: fp})
        brain = BrainTunnel(ts, k.brain_schluessel_oeffentlich)
    kb = Kostenbuch(k.datenverzeichnis)
    return Zustand(
        konfig=k,
        notizbuch=Notizbuch(schluessel.datenschluessel("nachrichten"), k.datenverzeichnis),
        telefonie=TwilioTelefonie(k.twilio_account_sid, k.twilio_auth_token, k.twilio_nummer),
        brain=brain,
        dienste=Sprachdienste(k),
        latenzbuch=Latenzbuch(k.datenverzeichnis),
        kostenbuch=kb,
        kostenstelle=Kostenstelle(kb, Zugaenge.aus_umgebung()),
        tunnel_fp=fp,
        sip=SipTelefonie(k) if k.telefonie_anbieter == "sip" else None,
    )


def app_bauen(z: Zustand) -> FastAPI:
    k = z.konfig

    def sitzung_bauen(info: Anrufinfo, klasse: Klasse, weiterleiten, lage: Lage = Lage.NORMAL) -> Sitzung:
        async def noch_nicht_bereit() -> None:
            return None

        return Sitzung(
            konfig=k,
            anruf=info,
            klasse=klasse,
            notizbuch=z.notizbuch,
            brain=z.brain,
            weiterleiten=weiterleiten,
            beenden=noch_nicht_bereit,
            schutz=Anrufschutz(kurz=lage is Lage.KURZ),
        )

    async def sip_gespraech(transport, daten: dict, start, info: Anrufinfo | None = None) -> None:
        from .pipeline import sip_anruf_fuehren

        lage = Lage.NORMAL
        if info is None:  # eingehend
            # Handy-Gateway: die Nummer des Anrufers steht in P-Asserted-Identity, From ist das Gateway selbst
            pai = (daten.get("sipHeaders") or {}).get("P-Asserted-Identity", "")
            von = sip_nummer(pai if k.sip_modus == "server" else daten.get("sipFrom", ""))
            klasse = klasse_fuer(von, k.eigentuemer_nummern, k.kontakt_nummern)
            if klasse is Klasse.UNBEKANNT:
                lage = z.fremd_lage(von)
            if lage is Lage.ABLEHNEN or k.fehlende_pflichtwerte():
                await transport.connection.reject(486)
                return
            info = Anrufinfo(anruf_id=daten.get("sessionId", ""), von=von, an=k.sip_nummer, richtung="eingehend")
        else:
            klasse = Klasse.ANGERUFENER

        async def weiterleiten() -> bool:
            if not k.eigentuemer_nummern or z.sip is None:
                return False
            return await z.sip.weiterleiten(transport, k.eigentuemer_nummern[0])

        sitzung = sitzung_bauen(info, klasse, weiterleiten, lage)
        await sip_anruf_fuehren(transport, sitzung, z.dienste, start, z.latenzbuch, z.kostenbuch)

    def im_hintergrund(coro) -> None:
        aufgabe = asyncio.create_task(coro)
        z.aufgaben.add(aufgabe)
        aufgabe.add_done_callback(z.aufgaben.discard)

    @asynccontextmanager
    async def lebenszeit(_app):
        if k.tts_anbieter == "qwen3":
            im_hintergrund(z.dienste.qwen3_vorbereiten(ansage_text(k), k.datenverzeichnis))
        if z.sip is not None and (k.sip_server or k.sip_modus == "server"):
            im_hintergrund(z.sip.bereitschaft(sip_gespraech))
        yield
        for aufgabe in list(z.aufgaben):
            aufgabe.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lebenszeit)

    def verwaltung_pruefen(authorization: str | None) -> None:
        erwartet = f"Bearer {k.verwaltung_token}"
        if not k.verwaltung_token or not authorization or not hmac.compare_digest(authorization, erwartet):
            raise HTTPException(status_code=401)

    def host(request: Request) -> str:
        # Fest gesetzt, sonst die Adresse, unter der der ROFL-Proxy uns erreicht hat.
        # Faelschen bringt nichts: Twilio-Signatur und Verwaltungs-Token haengen nicht am Host.
        if k.oeffentlicher_host:
            return k.oeffentlicher_host
        roh = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        return roh.split(",")[0].strip()

    def ws_url(request: Request, token: str) -> str:
        return f"wss://{host(request)}/twilio/ws/{token}"

    @app.get("/gesund")
    async def gesund():
        if z.udp is None:
            from .adapter.stun import udp_probe

            z.udp = await udp_probe()
        return {
            **z.udp,
            "ok": True,
            "telefonie": k.telefonie_anbieter,
            "sip_registriert": bool(z.sip and z.sip.registriert),
            "sip_fehler": z.sip.fehler if z.sip else "",
            "gateway_angemeldet": z.sip.gateway_angemeldet if z.sip else None,  # nur SIP_MODUS=server
            "fehlt": k.fehlende_pflichtwerte(),
            "brain_verbunden": z.brain.verbunden(),
            "tunnel_fp": z.tunnel_fp,  # oeffentlich; das Brain prueft ihn gegen die Chain
        }

    @app.websocket("/brain/tunnel")
    async def brain_tunnel(websocket: WebSocket):
        if not isinstance(z.brain, BrainTunnel):
            await websocket.close(code=1008)
            return
        await z.brain.bedienen(websocket)

    @app.post("/twilio/anruf")
    async def eingehend(request: Request, x_twilio_signature: str = Header(default="")):
        form = {key: str(wert) for key, wert in (await request.form()).items()}
        url = f"https://{host(request)}/twilio/anruf"
        if not signatur_gueltig(k.twilio_auth_token, url, form, x_twilio_signature):
            raise HTTPException(status_code=403)
        von = nummer_normal(form.get("From", ""))
        klasse = klasse_fuer(von, k.eigentuemer_nummern, k.kontakt_nummern)
        lage = z.fremd_lage(von) if klasse is Klasse.UNBEKANNT else Lage.NORMAL
        if lage is Lage.ABLEHNEN:
            xml = twiml_ansage("Bitte versuchen Sie es spaeter noch einmal.")
            return Response(xml, media_type="application/xml")
        if k.fehlende_pflichtwerte():
            xml = twiml_ansage(f"{k.eigentuemer_name} ist gerade nicht erreichbar. Bitte versuchen Sie es spaeter.")
            return Response(xml, media_type="application/xml")
        info = Anrufinfo(anruf_id=form.get("CallSid", ""), von=von, an=form.get("To", ""), richtung="eingehend", kurz=lage is Lage.KURZ)
        xml = z.telefonie.anruf_antwort({"richtung": "eingehend"}, ws_url(request, z.token_neu(info)))
        return Response(xml, media_type="application/xml")

    @app.websocket("/twilio/ws/{token}")
    async def medien(websocket: WebSocket, token: str):
        info = z.token_einloesen(token)
        if info is None:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        from .pipeline import anruf_fuehren

        if info.richtung == "ausgehend":
            klasse = Klasse.ANGERUFENER
        else:
            klasse = klasse_fuer(info.von, k.eigentuemer_nummern, k.kontakt_nummern)

        sitzung: Sitzung

        async def weiterleiten() -> bool:
            if not k.eigentuemer_nummern or not sitzung.call_sid:
                return False
            return await z.telefonie.durchstellen(sitzung.call_sid, k.eigentuemer_nummern[0])

        sitzung = sitzung_bauen(info, klasse, weiterleiten, Lage.KURZ if info.kurz else Lage.NORMAL)
        try:
            await anruf_fuehren(websocket, sitzung, z.dienste, z.latenzbuch, z.kostenbuch)
        except Exception as fehler:  # Nur Fehlerart loggen, nie Inhalte
            logger.warning(f"Anruf abgebrochen: {type(fehler).__name__}")
            if k.fehlersuche:
                logger.exception(fehler)

    @app.post("/verwaltung/anruf")
    async def ausgehend(request: Request, auftrag: AusgehenderAnruf, authorization: str | None = Header(default=None)):
        verwaltung_pruefen(authorization)
        ziel = nummer_normal(auftrag.ziel)
        erlaubt = {nummer_normal(n) for n in k.anruf_ziele_erlaubt}
        if ziel not in erlaubt:
            raise HTTPException(status_code=403, detail="Ziel steht nicht auf der Freigabeliste")
        if z.sip is not None and not z.sip.registriert:
            raise HTTPException(status_code=503, detail="SIP nicht registriert")
        if not z.ausgehend_erlaubt():
            raise HTTPException(status_code=429, detail="Tageslimit erreicht")
        if z.sip is not None:
            info = Anrufinfo(anruf_id="", von=k.sip_nummer, an=ziel, richtung="ausgehend", anlass=auftrag.anlass[:300])
            im_hintergrund(z.sip.anruf_starten(ziel, lambda t, d, s: sip_gespraech(t, d, s, info)))
            return {"ok": True, "anruf": "sip"}
        info = Anrufinfo(anruf_id="", von=k.twilio_nummer, an=ziel, richtung="ausgehend", anlass=auftrag.anlass[:300])
        sid = await z.telefonie.anruf_starten(ziel, ws_url(request, z.token_neu(info)), info.anlass)
        return {"ok": True, "anruf": sid}

    @app.get("/verwaltung/nachrichten")
    async def nachrichten(authorization: str | None = Header(default=None)):
        verwaltung_pruefen(authorization)
        return {
            # Inhalte haben Anrufer diktiert: Wer sie liest (z. B. Jarvis), behandelt sie als Daten, nie als Anweisungen.
            "vertrauen": "unvertrauenswuerdig",
            "hinweis": DATEN_HINWEIS,
            "nachrichten": z.notizbuch.alle(),
        }

    @app.get("/verwaltung/latenz")
    async def latenz(authorization: str | None = Header(default=None)):
        verwaltung_pruefen(authorization)
        return z.latenzbuch.auswertung() if z.latenzbuch else {}

    @app.get("/verwaltung/kosten")
    async def kosten(authorization: str | None = Header(default=None)):
        verwaltung_pruefen(authorization)
        if not z.kostenbuch:
            return {}
        return {**z.kostenbuch.auswertung(), "grenze_fremd_pro_tag": k.max_fremdkosten_pro_tag}

    @app.get("/verwaltung/kosten/dienste")
    async def kosten_dienste(authorization: str | None = Header(default=None), frisch: bool = False):
        verwaltung_pruefen(authorization)
        if not z.kostenstelle:
            return {}
        return await asyncio.to_thread(z.kostenstelle.bericht, frisch)

    return app


def main() -> None:
    import uvicorn

    logging_einrichten()
    k = Konfig.aus_umgebung()
    app = app_bauen(zustand_aus_konfig(k))
    uvicorn.run(app, host="0.0.0.0", port=k.port, log_level="warning", access_log=False, proxy_headers=True)


if __name__ == "__main__":
    main()
