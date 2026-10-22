"""Speech engines. Each turns a paragraph into 24 kHz mono float32 audio."""

from ..settings import TtsSettings
from .base import Speaker
from .edge import EdgeSpeaker, edge_locale, edge_voices
from .kokoro import OnnxSpeaker, TorchSpeaker, voice_names

ENGINES = {
    "onnx": "Kokoro (ONNX Runtime)",
    "torch": "Kokoro (PyTorch)",
    "edge": "Microsoft Edge (online)",
}


def make_speaker(settings: TtsSettings) -> Speaker:
    if settings.engine == "edge":
        return EdgeSpeaker(settings)
    if settings.engine == "torch":
        return TorchSpeaker(settings)
    return OnnxSpeaker(settings)


def phonemize(settings: TtsSettings, text: str) -> str:
    """The phonemes the engine would speak for text (handy for writing dictionary entries)."""
    from ..sources.text import clean_text
    return make_speaker(settings).phonemes(clean_text(text))
