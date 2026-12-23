"""Deepgram soll Anrufe nicht fuer sein Model Improvement Program verwenden (mip_opt_out)."""

from telefon_agent.adapter.sprachdienste import Sprachdienste
from telefon_agent.konfig import Konfig


def test_standard_ist_opt_out(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_MIP_OPT_OUT", raising=False)
    assert Konfig.aus_umgebung().deepgram_mip_opt_out is True
    monkeypatch.setenv("DEEPGRAM_MIP_OPT_OUT", "0")
    assert Konfig.aus_umgebung().deepgram_mip_opt_out is False


def test_stt_und_tts_senden_opt_out():
    d = Sprachdienste(Konfig(deepgram_api_key="x", tts_anbieter="deepgram"))
    assert d.stt()._mip_opt_out is True
    assert d.tts()._mip_opt_out is True
