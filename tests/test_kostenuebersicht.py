"""Kosten je Dienst: Zuordnung, Anbieter-Abrufe (ohne Netz), Route und keine Schluessel im Ergebnis."""

from datetime import datetime, timezone

from telefon_agent.adapter import abrechnung
from telefon_agent.adapter.abrechnung import Abruffehler, Kostenstelle, Zugaenge, alle_abrufen
from telefon_agent.kern.kosten import Kostenbuch, Mengen
from telefon_agent.kern.kostenuebersicht import dienst_der_teile, konten_laden, uebersicht

GEHEIM = "sk-ant-usr-GEHEIM-123"
JETZT = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)


def falsches_netz(antworten: dict):
    """Ersetzt _holen: liefert je URL-Anfang eine Antwort oder wirft Abruffehler."""
    gesehen = []

    def holen(url, kopf):
        gesehen.append((url, kopf))
        for anfang, antwort in antworten.items():
            if url.startswith(anfang):
                if isinstance(antwort, Exception):
                    raise antwort
                return antwort
        raise Abruffehler("HTTP 404")

    holen.gesehen = gesehen
    return holen


ANTWORTEN = {
    "https://api.anthropic.com/v1/organizations/cost_report": {
        "data": [{"results": [{"amount": "123.5", "currency": "USD"}]}, {"results": [{"amount": "76.5"}]}],
        "has_more": False,
    },
    "https://api.deepgram.com/v1/projects/p1/balances": {"balances": [{"amount": 187.25, "units": "usd"}]},
    "https://api.deepgram.com/v1/projects": {"projects": [{"project_id": "p1"}]},
    "https://api.twilio.com/2010-04-01/Accounts/AC1/Balance.json": {"balance": "0.00", "currency": "usd"},
    "https://api.twilio.com/2010-04-01/Accounts/AC1/Usage": {"usage_records": [{"price": "0.42"}]},
    "https://api.thunderphone.com/v1/billing": {"account": {"balance_cents": 0, "test_call_budget_remaining_cents": 795, "month_spend_cents": 5}},
}

ZUGAENGE = Zugaenge(anthropic_schluessel=GEHEIM, anthropic_guthaben="72@2026-12-01", deepgram_schluessel="dg",
                    twilio_sid="AC1", twilio_token="tw", thunderphone_schluessel="sk_live_x")


def test_anbieter_werte_werden_richtig_gelesen():
    w = alle_abrufen(ZUGAENGE, JETZT, falsches_netz(ANTWORTEN))
    assert w["anthropic"]["monat"] == 2.0  # 200 Cent
    assert w["anthropic"]["guthaben"] == 70.0
    assert w["deepgram"]["guthaben"] == 187.25
    assert w["twilio"]["guthaben"] == 0.0 and w["twilio"]["monat"] == 0.42 and w["twilio"]["waehrung"] == "USD"
    assert w["thunderphone"]["gratis_rest"] == 7.95 and w["thunderphone"]["monat"] == 0.05


def test_fehler_und_fehlende_schluessel_ohne_geheimnisse():
    netz = falsches_netz({"https://api.anthropic.com": Abruffehler("HTTP 401")})
    w = alle_abrufen(ZUGAENGE, JETZT, netz)
    assert w["anthropic"]["quelle"] == "fehler" and w["anthropic"]["fehler"] == "HTTP 401"
    assert "Admin" in w["anthropic"]["hinweis"]
    assert GEHEIM not in str(w) and "sk_live_x" not in str(w)
    leer = alle_abrufen(Zugaenge(), JETZT, netz)
    assert all(v["quelle"] == "nicht_eingerichtet" for v in leer.values())


def test_nur_admin_schluessel_fragt_claude_kosten_ab():
    assert Zugaenge.aus_umgebung({"ANTHROPIC_API_KEY": "sk-ant-usr-x"}).anthropic_schluessel == ""
    assert Zugaenge.aus_umgebung({"ANTHROPIC_ADMIN_KEY": "sk-ant-admin01-y"}).anthropic_schluessel == "sk-ant-admin01-y"
    z = Zugaenge.aus_umgebung({"DEEPGRAM_API_KEY": "a", "DEEPGRAM_ABRECHNUNG_KEY": "b"})
    assert z.deepgram_schluessel == "b"


def test_teilkosten_landen_beim_richtigen_dienst():
    konten = konten_laden()
    e = {"telefonie": "twilio", "tts": "deepgram", "kosten": {"llm": 0.01, "stt": 0.02, "tts": 0.03, "telefonie": 0.04, "summe": 0.1}}
    assert dienst_der_teile(konten, e) == {"anthropic": 0.01, "deepgram": 0.05, "twilio": 0.04}
    e2 = {"telefonie": "sip", "tts": "pocket", "kosten": {"llm": 0.01, "tts": 0.0, "telefonie": 0.02, "summe": 0.03}}
    assert dienst_der_teile(konten, e2) == {"anthropic": 0.01, "sipload": 0.02}


def test_uebersicht_summen_und_fixkosten(tmp_path):
    kb = Kostenbuch(str(tmp_path))
    jetzt = 1_800_000_000
    m = Mengen(eingabe_tokens=1_000_000, ausgabe_tokens=0, stt_sekunden=60)
    kb.gespraech_ablegen(m, "claude-haiku-5-5", "pocket", "twilio", 60, jetzt=jetzt)
    kb.gespraech_ablegen(m, "claude-haiku-5-5", "pocket", "browser", 60, jetzt=jetzt - 40 * 86400)
    u = uebersicht(kb.eintraege(), {}, konten_laden(), {"rofl_netz": "testnet"}, jetzt=jetzt)
    d = {x["kennung"]: x for x in u["dienste"]}
    assert d["anthropic"]["gezaehlt"]["gesamt"] == 0.2 and d["anthropic"]["gezaehlt"]["heute"] == 0.1
    assert d["anthropic"]["gezaehlt"]["gespraeche"] == 2
    assert d["twilio"]["gezaehlt"]["heute"] > 0 and d["twilio"]["fix"] == []  # ohne Nummer keine Grundgebuehr
    assert d["oasis"]["fix"][0]["betrag"] == 0.0
    assert u["gezaehlt_summe"]["gesamt"] == round(sum(x["gezaehlt"]["gesamt"] for x in u["dienste"]), 6)
    assert u["gespraeche"][0]["dienste"]["anthropic"] == 0.1
    mainnet = uebersicht([], {}, konten_laden(), {"rofl_netz": "mainnet", "twilio_nummer": "+1555"})
    d = {x["kennung"]: x for x in mainnet["dienste"]}
    assert d["oasis"]["fix"][0]["betrag"] == 45.0 and d["twilio"]["fix"][0]["betrag"] == 1.15


def test_kostenstelle_puffert_anbieter(tmp_path):
    netz = falsches_netz(ANTWORTEN)
    ks = Kostenstelle(Kostenbuch(str(tmp_path)), ZUGAENGE, holen=netz)
    ks.bericht()
    n = len(netz.gesehen)
    ks.bericht()
    assert len(netz.gesehen) == n
    ks.bericht(frisch=True)
    assert len(netz.gesehen) == 2 * n


def test_route_kosten_dienste(tmp_path):
    from tests.test_kern import client

    c, z = client(tmp_path)
    z.kostenstelle = Kostenstelle(Kostenbuch(str(tmp_path)), ZUGAENGE, holen=falsches_netz(ANTWORTEN))
    assert c.get("/verwaltung/kosten/dienste").status_code == 401
    r = c.get("/verwaltung/kosten/dienste", headers={"Authorization": f"Bearer {z.konfig.verwaltung_token}"})
    assert r.status_code == 200
    namen = [d["name"] for d in r.json()["dienste"]]
    assert {"Claude API", "Deepgram", "Twilio", "Oasis ROFL", "ThunderPhone", "sipload free"} <= set(namen)
    assert GEHEIM not in r.text


def test_kostenbericht_tabelle():
    from telefon_agent.kostenbericht import geld, tabelle

    assert geld(0.004) == "0,40 ct" and geld(14.99, "EUR") == "14,99 €"
    u = uebersicht([], alle_abrufen(ZUGAENGE, JETZT, falsches_netz(ANTWORTEN)), konten_laden())
    t = tabelle(u)
    assert "Deepgram" in t and "Guthaben 187,25 $" in t and "Gratis-Rest 7,95 $" in t


def test_holen_gibt_keine_antworttexte_preisgeben(monkeypatch):
    import urllib.error

    def kaputt(*_a, **_k):
        raise urllib.error.HTTPError("https://x", 403, "verboten " + GEHEIM, {}, None)

    monkeypatch.setattr(abrechnung.urllib.request, "urlopen", kaputt)
    try:
        abrechnung._holen("https://x", {"x-api-key": GEHEIM})
    except Abruffehler as f:
        assert str(f) == "HTTP 403"


def test_sip_ausgehend_zaehlt_zum_sip_anbieter():
    from telefon_agent.kern.kostenuebersicht import dienst_der_teile, konten_laden

    eintrag = {"telefonie": "sip_ausgehend", "kosten": {"telefonie": 0.16, "llm": 0.01}}
    teile = dienst_der_teile(konten_laden(), eintrag)
    assert "sonstiges" not in teile and teile.get("sipload") == 0.16


def test_tagessumme_in_ortszeit(tmp_path, monkeypatch):
    """Anruf um 0:30 Uhr Berliner Zeit zaehlt zum neuen Tag, auch wenn der Container in UTC laeuft."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from telefon_agent.kern.kosten import Kostenbuch, Mengen
    from telefon_agent.kern.kostenuebersicht import konten_laden, uebersicht

    monkeypatch.setenv("ZEITZONE", "Europe/Berlin")
    monkeypatch.setenv("TZ", "UTC")
    berlin = ZoneInfo("Europe/Berlin")
    anruf = datetime(2026, 12, 24, 0, 30, tzinfo=berlin).timestamp()   # 23.12. 23:30 UTC
    spaeter = datetime(2026, 12, 24, 9, 0, tzinfo=berlin).timestamp()
    kb = Kostenbuch(str(tmp_path))
    kb.gespraech_ablegen(Mengen(stt_sekunden=60), "claude-haiku-5-5", "qwen3", "sip", 60, jetzt=anruf)

    a = kb.auswertung(jetzt=spaeter)
    assert a["heute"] == a["gesamt"] > 0
    u = uebersicht(kb.eintraege(), {}, konten_laden(), jetzt=spaeter)
    assert u["gezaehlt_summe"]["heute"] == u["gezaehlt_summe"]["gesamt"] > 0
