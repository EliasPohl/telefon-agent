"""Dazwischenreden am Telefon: nach jeder Unterbrechung steht nur das wirklich Gesagte im Kontext,
die alte Antwort wird geschlossen und nichts doppelt gespeichert (Pipecat-Aggregator wie in pipeline.py)."""
import asyncio

from pipecat.frames.frames import (
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    TTSTextFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.tests.utils import SleepFrame, run_test
from pipecat.utils.text.base_text_aggregator import TextType


def test_fuenf_unterbrechungen_nur_gesagtes_im_kontext():
    kontext = LLMContext()
    _nutzer, assistent = LLMContextAggregatorPair(kontext)
    frames = []
    for i in range(1, 6):
        frames += [
            LLMFullResponseStartFrame(),
            TTSTextFrame(f"Antwort {i} Anfang", text_type=TextType.WORD),
            SleepFrame(0.05),
            InterruptionFrame(),
            SleepFrame(0.05),
        ]
    frames += [LLMFullResponseStartFrame(), TTSTextFrame("Antwort 6 ganz", text_type=TextType.WORD),
               LLMFullResponseEndFrame(), SleepFrame(0.05)]
    asyncio.run(run_test(assistent, frames_to_send=frames))

    texte = [m["content"] if isinstance(m["content"], str) else " ".join(t["text"] for t in m["content"])
             for m in kontext.get_messages() if m["role"] == "assistant"]
    assert len(texte) == 6, texte
    for i, text in enumerate(texte, start=1):
        assert f"Antwort {i}" in text
        assert sum(f"Antwort {j}" in text for j in range(1, 7)) == 1, f"Antworten vermischt: {text}"
