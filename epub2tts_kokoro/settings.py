"""TtsSettings: everything that shapes the spoken audio, shared by all engines."""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .epub2tts_kokoro import ONNX_LANGS

# Bump when textnorm changes what gets spoken, so cached chapter audio is re-rendered
TEXT_VERSION = 1


@dataclass
class TtsSettings:
    model_path: str = ""          # onnx engine only
    voices_path: str = ""         # onnx engine only
    engine: str = "onnx"          # "onnx" (kokoro-onnx) or "torch" (kokoro + PyTorch)
    voice: str = "af_heart"
    blend_voice: str = ""         # second voice to mix in ("" = none)
    blend_amount: float = 0.5     # share of blend_voice, 0..1
    lang: str = ""                # "" = derived from the voice name
    speed: float = 1.0            # kokoro-onnx accepts 0.5..2.0
    sentence_pause: float = 0.25  # seconds, added by kokoro-onnx after . ! ? (onnx only)
    clause_pause: float = 0.1     # seconds, added by kokoro-onnx after , ; : (onnx only)
    trim: bool = True             # trim the model's silence between batches (onnx only)
    paragraph_pause: float = 0.6  # seconds
    chapter_pause: float = 2.0    # seconds
    read_titles: bool = True
    provider: str = ""            # ONNX Runtime execution provider ("" = default)
    dictionary: str = ""          # pronunciation dictionary file ("" = none)

    @property
    def language(self) -> str:
        return self.lang or ONNX_LANGS.get(self.voice[:1], "en-us")

    def audio_key(self) -> str:
        """Everything that changes the rendered audio, for cache invalidation."""
        d = asdict(self)
        d["model_path"] = Path(self.model_path).name
        del d["voices_path"], d["provider"]
        d["text_version"] = TEXT_VERSION
        if self.dictionary:
            # Editing the dictionary should re-render, so key on its contents
            d["dictionary"] = hashlib.sha1(Path(self.dictionary).read_bytes()).hexdigest()
        return json.dumps(d, sort_keys=True)


# Short language tags for sample file names (us_adam rather than am_adam)
_LANG_ABBR = {"a": "us", "b": "uk", "e": "es", "f": "fr", "h": "hi", "i": "it",
              "j": "ja", "p": "pt", "z": "zh"}


def _voice_abbr(voice: str) -> str:
    prefix, _, name = voice.partition("_")
    return f"{_LANG_ABBR.get(prefix[:1], prefix)}_{name}" if name else voice


def _hundredths(seconds: float) -> str:
    return str(round(seconds * 100))


def sample_stem(s: TtsSettings, paragraphs: int = 1) -> str:
    """File name describing the settings, e.g. us_adam_spd95_sp25s_cp10s."""
    voice = _voice_abbr(s.voice)
    if s.blend_voice and s.blend_amount > 0:
        voice += f"+{_voice_abbr(s.blend_voice)}{round(s.blend_amount * 100)}"
    parts = [voice]
    if s.lang and s.lang != ONNX_LANGS.get(s.voice[:1]):
        parts.append(s.lang.replace("-", ""))
    parts.append(f"spd{round(s.speed * 100)}")
    if s.engine == "onnx":
        parts += [f"sp{_hundredths(s.sentence_pause)}s", f"cp{_hundredths(s.clause_pause)}s"]
        if not s.trim:
            parts.append("notrim")
    if paragraphs > 1:
        parts.append(f"pp{_hundredths(s.paragraph_pause)}s")
    if s.dictionary:
        parts.append("dict")
    if s.engine == "torch":
        parts.append("torch")
    return "_".join(parts)
