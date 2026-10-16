"""Audiobook building blocks used by the GUI.

EPUB -> folder of per-chapter .txt files, .txt/.md (file or folder) -> chapters,
and chapters -> M4B / per-chapter M4A / single M4A using kokoro-onnx.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from .epub2tts_kokoro import (ONNX_LANGS, chap2text_epub, conditional_sentence_case, get_epub_cover,
                              toc_titles)
from .textnorm import looks_like_heading, normalize, normalize_title, spoken_numbers

# Bump when textnorm changes what gets spoken, so cached chapter audio is re-rendered
TEXT_VERSION = 1

SAMPLE_RATE = 24000
TEXT_SUFFIXES = (".txt", ".md")
COVER_NAMES = ("cover.png", "cover.jpg", "cover.jpeg")
BOOK_INFO = "book.json"
WORK_ROOT = Path(tempfile.gettempdir()) / "epub2tts-kokoro-work"

OUTPUT_MODES = {
    "m4b": "M4B audiobook (with chapters)",
    "chapters": "One .m4a per chapter",
    "single": "Single .m4a",
}

# Hide ffmpeg's console window when running under pythonw
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class Stopped(Exception):
    """Raised when the user stops a conversion."""


@dataclass
class Chapter:
    title: str
    paragraphs: list[str] = field(default_factory=list)


@dataclass
class Book:
    name: str           # used for output file names
    title: str
    author: str
    chapters: list[Chapter]
    cover: Path | None = None
    track: tuple[int, int] | None = None  # (n, total) of a single file within its folder


def safe_filename(name: str, max_len: int = 120) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].rstrip(" .") or "untitled"


# ── Text / markdown parsing ──────────────────────────────────────────────────

_HEADING = re.compile(r"^(#{1,6})\s*(.*?)\s*#*\s*$")
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_RULE = re.compile(r"^([-*_])(\s*\1){2,}$")
_HEADER_LINE = re.compile(r"^(Title|Author):\s*(.*)$")
_NUMBER_PREFIX = re.compile(r"^\d+[\s._-]+")


def clean_text(text: str) -> str:
    """Strip markdown/HTML syntax, then rewrite symbols, abbreviations, etc. for reading aloud."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[\^[^\]]*\]", "", text)                   # footnote refs
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # links
    text = re.sub(r"<[^>]+>", "", text)                        # html tags
    text = re.sub(r"`([^`]*)`", r"\1", text)                   # inline code
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)            # bold
    text = re.sub(r"(?<!\w)([*_])(.+?)\1(?!\w)", r"\2", text)  # italics
    text = text.replace("*", "").replace("|", ", ")
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"[‘’]", "'", text)
    text = text.replace("--", ", ")
    return normalize(re.sub(r"\s+", " ", text).strip())


def parse_text(text: str, default_title: str) -> tuple[str | None, str | None, list[Chapter]]:
    """Split .txt/.md content into chapters at '#' headings.

    Returns (title, author, chapters); title/author come from optional
    'Title:' / 'Author:' lines at the top of the file.
    """
    lines = text.splitlines()
    meta = {}
    while lines and len(meta) < 2 and (m := _HEADER_LINE.match(lines[0].strip())):
        meta[m.group(1)] = m.group(2).strip()
        lines.pop(0)

    chapters: list[Chapter] = []
    buf: list[str] = []
    in_code = False

    def flush():
        if not buf:
            return
        para = clean_text(" ".join(buf))
        buf.clear()
        if any(c.isalnum() for c in para):
            if not chapters:
                chapters.append(Chapter(default_title))
            chapters[-1].paragraphs.append(para)

    for raw in lines:
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            flush()
            in_code = not in_code
            continue
        if in_code:
            continue
        if m := _HEADING.match(line):
            flush()
            title = normalize_title(clean_text(m.group(2))) or default_title
            if chapters and not chapters[-1].paragraphs:
                # e.g. "# Part One" directly followed by "## Chapter 1"
                chapters[-1].title += f". {title}"
            else:
                chapters.append(Chapter(title))
            continue
        if not line or _RULE.match(line):
            flush()
            continue
        line = re.sub(r"^(>\s*)+", "", line)
        if _LIST_ITEM.match(line):
            flush()
            buf.append(_LIST_ITEM.sub("", line))
            flush()
            continue
        buf.append(line)
    flush()

    chapters = [c for c in chapters if c.paragraphs]
    return meta.get("Title"), meta.get("Author"), chapters


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def text_files(folder: Path) -> list[Path]:
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES),
                  key=_natural_key)


def load_book(path: Path) -> Book:
    """Load a .txt/.md file, or a folder of them (one or more chapters per file)."""
    path = Path(path)
    if path.is_dir():
        files = text_files(path)
        if not files:
            raise ValueError(f"No .txt or .md files in {path}")
        title, author = path.name, ""
        info_file = path / BOOK_INFO
        info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
        chapters = []
        for i, f in enumerate(files):
            t, a, chs = parse_text(f.read_text(encoding="utf-8"), _NUMBER_PREFIX.sub("", f.stem))
            if i == 0:
                title, author = t or title, a or author
            chapters += chs
        cover = next((path / n for n in COVER_NAMES if (path / n).exists()), None)
        return Book(path.name, info.get("title") or title, info.get("author") or author, chapters, cover)

    t, a, chapters = parse_text(path.read_text(encoding="utf-8"), path.stem)
    cover = next((c for c in (path.with_suffix(".png"), path.with_suffix(".jpg")) if c.exists()), None)
    # A chapter file inside a book folder takes the folder's title, author and cover
    folder = path.parent
    info_file = folder / BOOK_INFO
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
    cover = cover or next((folder / n for n in COVER_NAMES if (folder / n).exists()), None)
    siblings = text_files(folder)
    track = (siblings.index(path) + 1, len(siblings)) if path in siblings else None
    return Book(path.stem, info.get("title") or t or path.stem, info.get("author") or a or "",
                chapters, cover, track)


# ── EPUB extraction ──────────────────────────────────────────────────────────

def epub_info(epub_path: Path) -> tuple[str, str]:
    from ebooklib import epub
    book = epub.read_epub(str(epub_path))
    title = book.get_metadata("DC", "title")
    author = book.get_metadata("DC", "creator")
    return (title[0][0] if title else Path(epub_path).stem,
            author[0][0] if author else "")


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.casefold())


def _same_words(a: str, b: str) -> bool:
    return _words(a) == _words(b)


def _contains_words(longer: str, shorter: str) -> bool:
    """Whether shorter's words end longer's ('RENDEZVOUS 1: CHIMPANZEES', 'CHIMPANZEES')."""
    a, b = _words(longer), _words(shorter)
    return bool(b) and a[-len(b):] == b


def extract_epub(epub_path: Path, out_dir: Path) -> list[Path]:
    """Write each EPUB chapter to out_dir as 'NN Title.txt', plus cover and book.json."""
    import ebooklib
    from ebooklib import epub
    from PIL import Image

    epub_path, out_dir = Path(epub_path), Path(out_dir)
    book = epub.read_epub(str(epub_path))
    title, author = epub_info(epub_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / BOOK_INFO).write_text(json.dumps({"title": title, "author": author}, indent=2),
                                     encoding="utf-8")

    cover = get_epub_cover(str(epub_path))
    if cover is not None:
        Image.open(cover).save(out_dir / "cover.png")
        print("Saved cover.png")

    toc = toc_titles(book)
    items = {item.get_id(): item for item in book.get_items() if item.get_type() == ebooklib.ITEM_DOCUMENT}
    chapters = []
    carried = ""  # the title of a page that had nothing but its title
    for item_id, linear in book.spine:
        item = items.get(item_id)
        if item is None or linear != "yes":
            continue
        ch_title, paragraphs = chap2text_epub(item.get_content(), item_id=item_id, toc=toc,
                                              item_name=item.get_name())
        ch_title = normalize_title(clean_text(ch_title or ""))
        # chap2text_epub's last resort; not a real title
        fallback = normalize_title(item_id.replace(".xhtml", "").replace("_", " ").title())
        if ch_title == fallback:
            ch_title = ""
        paragraphs = [clean_text(p) for p in paragraphs]
        paragraphs = [p for p in paragraphs if p]
        if paragraphs and looks_like_heading(paragraphs[0]):
            # A heading styled as a <p>: use it when there's no real title, or when it's a
            # fuller version of the TOC's ('RENDEZVOUS 1: CHIMPANZEES' vs 'CHIMPANZEES')
            heading = normalize_title(paragraphs[0])
            if not ch_title or _contains_words(heading, ch_title):
                ch_title = heading
        # Books that style the title as a <p> would otherwise have it read twice
        if paragraphs and ch_title and _same_words(paragraphs[0], ch_title):
            paragraphs.pop(0)
        if not paragraphs:
            if ch_title:
                carried = f"{carried}. {ch_title}" if carried else ch_title
            continue
        if carried:
            ch_title = f"{carried}. {ch_title}" if ch_title else carried
            carried = ""
        chapters.append((ch_title or fallback or f"Part {len(chapters) + 1}", paragraphs))

    width = max(2, len(str(len(chapters))))
    written = []
    for i, (ch_title, paragraphs) in enumerate(chapters, start=1):
        f = out_dir / f"{i:0{width}d} {safe_filename(ch_title, 80)}.txt"
        f.write_text(f"# {ch_title}\n\n" + "\n\n".join(paragraphs) + "\n", encoding="utf-8")
        written.append(f)
    print(f"Extracted {len(written)} chapters from '{title}' to {out_dir}")
    return written


# ── Speech synthesis (kokoro-onnx) ───────────────────────────────────────────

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


def unique_path(path: Path) -> Path:
    """path, or path with _2, _3, … appended if it already exists."""
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    return candidate


def voice_names(voices_path: str) -> list[str]:
    with np.load(voices_path) as voices:
        return sorted(voices.files)


_kokoro_cache: dict = {}


def _load_kokoro(model_path: str, voices_path: str, provider: str):
    key = (os.path.abspath(model_path), os.path.abspath(voices_path), provider)
    if key not in _kokoro_cache:
        from kokoro_onnx import Kokoro
        for p in (model_path, voices_path):
            if not os.path.isfile(p):
                raise FileNotFoundError(
                    f"{p} not found. Download the model and voices files from "
                    "https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0")
        # kokoro-onnx reads ONNX_PROVIDER when it creates the session
        if provider:
            os.environ["ONNX_PROVIDER"] = provider
        else:
            os.environ.pop("ONNX_PROVIDER", None)
        print(f"Loading {Path(model_path).name}…")
        _kokoro_cache.clear()
        _kokoro_cache[key] = Kokoro(model_path, voices_path)
    return _kokoro_cache[key]


def _prepare_text(text: str) -> str:
    from nltk.tokenize import sent_tokenize
    return " ".join(conditional_sentence_case(s.strip()) for s in sent_tokenize(text))


# ── Pronunciation dictionary ─────────────────────────────────────────────────

_DICT_LINE = re.compile(r"^(.+?)\s*=\s*(.+)$")


def load_dictionary(path: str) -> dict[str, str]:
    """Read 'word = /phonemes/' and 'word = respelling' lines ('#' starts a comment)."""
    entries = {}
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line or line.startswith("#"):
            continue
        m = _DICT_LINE.match(line)
        if not m:
            raise ValueError(f"{path} line {n}: expected 'word = /phonemes/' or 'word = respelling'")
        entries[m.group(1).strip().lower()] = m.group(2).strip()
    return entries


# Keyboard lookalikes the model doesn't know -> the IPA symbols they're meant to be
_PHONEME_LOOKALIKES = str.maketrans({"g": "ɡ", "'": "ˈ", "’": "ˈ"})


class Pronouncer:
    """Applies a pronunciation dictionary: respellings as text, phoneme entries as segments."""

    def __init__(self, entries: dict[str, str]):
        self.phonemes = {k: v[1:-1].strip().translate(_PHONEME_LOOKALIKES) for k, v in entries.items()
                         if len(v) > 2 and v[0] == v[-1] == "/"}
        self.respellings = {k: v for k, v in entries.items() if k not in self.phonemes}
        self._respell_re = self._pattern(self.respellings)
        self._phoneme_re = self._pattern(self.phonemes)

    @staticmethod
    def _pattern(words):
        if not words:
            return None
        alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)

    def respell(self, text: str) -> str:
        if self._respell_re is None:
            return text
        return self._respell_re.sub(lambda m: self.respellings[m.group(0).lower()], text)

    def split(self, text: str) -> list[tuple[str, str | None]]:
        """Respell, then split into (text, None) and (phonemes, word) segments."""
        text = self.respell(text)
        if self._phoneme_re is None:
            return [(text, None)]
        segments, pos = [], 0
        for m in self._phoneme_re.finditer(text):
            segments += [(text[pos:m.start()], None), (self.phonemes[m.group(0).lower()], m.group(0))]
            pos = m.end()
        segments.append((text[pos:], None))
        return [(t, word) for t, word in segments if t]

    def check_symbols(self, vocab):
        for word, ps in self.phonemes.items():
            unknown = sorted({c for c in ps if c not in vocab and not c.isspace()})
            if unknown:
                print(f"  dictionary: '{word}' uses symbols the model doesn't know, they'll be "
                      f"dropped: {' '.join(unknown)}")


def _pronouncer(settings) -> "Pronouncer | None":
    if not settings.dictionary:
        return None
    entries = load_dictionary(settings.dictionary)
    print(f"Loaded {len(entries)} dictionary entries from {Path(settings.dictionary).name}")
    return Pronouncer(entries)


# A made-up word espeak pronounces consistently, used to hold a dictionary word's place
_STAND_IN = "Zorbex"


class OnnxSpeaker:
    def __init__(self, settings: TtsSettings):
        self.s = settings
        self._stand_in_cache: dict[str, re.Pattern] = {}
        self.kokoro = _load_kokoro(settings.model_path, settings.voices_path, settings.provider)
        for v in filter(None, (settings.voice, settings.blend_voice)):
            if v not in self.kokoro.voices:
                raise ValueError(f"Voice '{v}' is not in {settings.voices_path}")
        style = self.kokoro.get_voice_style(settings.voice)
        if settings.blend_voice and settings.blend_amount > 0:
            other = self.kokoro.get_voice_style(settings.blend_voice)
            style = style * (1 - settings.blend_amount) + other * settings.blend_amount
        self.style = style
        self.pronouncer = _pronouncer(settings)
        if self.pronouncer:
            self.pronouncer.check_symbols(self.kokoro.tokenizer.vocab)

    def _espeak(self, text: str) -> str:
        return self.kokoro.tokenizer.phonemize(text, self.s.language)

    def _stand_in_pattern(self) -> re.Pattern:
        """Matches espeak's phonemes for _STAND_IN, whatever stress it gets."""
        if self.s.language not in self._stand_in_cache:
            core = re.sub("[ˈˌ]", "", self._espeak(f"a {_STAND_IN}").split()[-1])
            self._stand_in_cache[self.s.language] = re.compile(
                "[ˈˌ]?" + "".join(re.escape(c) + "[ˈˌ]?" for c in core))
        return self._stand_in_cache[self.s.language]

    def phonemes(self, text: str) -> str:
        text = _prepare_text(text)
        if self.s.language.startswith("en"):
            text = spoken_numbers(text)  # espeak-ng reads 1859 as "one thousand eight hundred..."
        if not self.pronouncer:
            return self._espeak(text)
        segments = self.pronouncer.split(text)
        entries = [seg for seg, word in segments if word]
        if not entries:
            return self._espeak("".join(seg for seg, _ in segments))
        # Phonemize the whole text with a stand-in for each dictionary word, so the words
        # around it keep their context (a lone trailing "a" would be read as the letter A)
        ps = self._espeak("".join(_STAND_IN if word else seg for seg, word in segments))
        hits = list(self._stand_in_pattern().finditer(ps))
        if len(hits) == len(entries):
            out, pos = [], 0
            for m, entry in zip(hits, entries):
                out += [ps[pos:m.start()], entry]
                pos = m.end()
            return "".join(out + [ps[pos:]])
        # Couldn't find the stand-ins: phonemize the pieces separately instead
        return " ".join(seg if word else self._espeak(seg) for seg, word in segments)

    def speak(self, text: str) -> np.ndarray:
        phonemes = self.phonemes(text)
        try:
            audio, _ = self.kokoro.create(
                phonemes, voice=self.style, speed=self.s.speed, lang=self.s.language,
                is_phonemes=True, trim=self.s.trim, sentence_pause=self.s.sentence_pause,
                clause_pause=self.s.clause_pause)
        except ValueError as e:
            # kokoro-onnx raises this for text with nothing pronounceable
            print(f"  skipped (nothing to say): {text[:60]!r} ({e})")
            return np.zeros(0, dtype=np.float32)
        return audio.astype(np.float32)


def _torch_device() -> str:
    import torch
    if torch.cuda.is_available():  # ROCm builds of torch report AMD GPUs here too
        print("Nvidia/AMD GPU available.")
        return "cuda"
    if torch.xpu.is_available():
        print("Intel XPU (GPU) available.")
        return "xpu"
    if torch.backends.mps.is_available():
        print("Apple MPS GPU available.")
        return "mps"
    if torch.is_vulkan_available():
        print("Vulkan GPU available.")
        return "vulkan"
    print("No GPU available. Using CPU.")
    return "cpu"


class TorchSpeaker:
    def __init__(self, settings: TtsSettings):
        from kokoro import KPipeline
        self.s = settings
        lang_code = next((k for k, v in ONNX_LANGS.items() if v == settings.lang), settings.voice[:1])
        self.pipeline = KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M",
                                  device=_torch_device())
        voice = self.pipeline.load_voice(settings.voice)
        if settings.blend_voice and settings.blend_amount > 0:
            other = self.pipeline.load_voice(settings.blend_voice)
            voice = voice * (1 - settings.blend_amount) + other * settings.blend_amount
        self.voice = voice
        self.pronouncer = _pronouncer(settings)
        # Misaki (English only) takes inline phonemes as [word](/phonemes/)
        self.inline_phonemes = lang_code in ("a", "b")
        if self.pronouncer:
            self.pronouncer.check_symbols(self.pipeline.model.vocab)
            if self.pronouncer.phonemes and not self.inline_phonemes:
                print("  dictionary: phoneme entries only work for English with the torch engine; "
                      "respellings still apply")

    def _misaki_text(self, text: str) -> str:
        text = _prepare_text(text)
        if not self.pronouncer:
            return text
        if not self.inline_phonemes:
            return self.pronouncer.respell(text)
        # Keep spaces around the inline [word](/phonemes/) so misaki sees it as its own token
        return " ".join(f"[{word.replace('[', '').replace(']', '')}](/{seg}/)" if word else seg.strip()
                        for seg, word in self.pronouncer.split(text) if word or seg.strip())

    def phonemes(self, text: str) -> str:
        return self.pipeline.g2p(self._misaki_text(text))[0]

    def speak(self, text: str) -> np.ndarray:
        chunks = [r.audio for r in self.pipeline(self._misaki_text(text), voice=self.voice,
                                                  speed=self.s.speed, split_pattern=r"\n\n\n")
                  if r.audio is not None]
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([c.detach().cpu().numpy() for c in chunks]).astype(np.float32)


def make_speaker(settings: TtsSettings):
    return TorchSpeaker(settings) if settings.engine == "torch" else OnnxSpeaker(settings)


def phonemize(settings: TtsSettings, text: str) -> str:
    """The phonemes the engine would speak for text (handy for writing dictionary entries)."""
    return make_speaker(settings).phonemes(clean_text(text))


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(max(seconds, 0) * SAMPLE_RATE), dtype=np.float32)


def render_chapter(speaker, chapter: Chapter, stop_event=None) -> np.ndarray:
    s = speaker.s
    parts = []
    # "# Title" is the heading the CLI's single-file EPUB export puts above "<book>, by <author>"
    if s.read_titles and chapter.title and chapter.title != "Title":
        parts += [speaker.speak(chapter.title.rstrip(".") + "."), _silence(s.paragraph_pause)]
    n = len(chapter.paragraphs)
    for j, para in enumerate(chapter.paragraphs, start=1):
        if stop_event is not None and stop_event.is_set():
            raise Stopped()
        parts += [speaker.speak(para), _silence(s.paragraph_pause)]
        if j % 10 == 0 and j < n:
            print(f"  {j}/{n} paragraphs")
    parts.append(_silence(s.chapter_pause - s.paragraph_pause))
    return np.concatenate(parts)


def sample_paragraphs(text: str) -> list[str]:
    paragraphs = (clean_text(p) for p in re.split(r"\n\s*\n", text))
    return [p for p in paragraphs if any(c.isalnum() for c in p)]


def render_sample(settings: TtsSettings, text: str, out_dir: Path, fmt: str = "wav",
                  bitrate: str = "128k") -> Path:
    """Speak a short text to out_dir/<settings-based name>.<fmt> (wav, mp3 or m4a)."""
    paragraphs = sample_paragraphs(text)
    if not paragraphs:
        raise ValueError("Nothing to say")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = unique_path(out_dir / f"{sample_stem(settings, len(paragraphs))}.{fmt}")

    speaker = make_speaker(settings)
    parts = []
    for p in paragraphs:
        parts += [speaker.speak(p), _silence(settings.paragraph_pause)]
    audio = np.concatenate(parts[:-1])

    if fmt == "wav":
        sf.write(str(out), audio, SAMPLE_RATE, subtype="PCM_16")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sample.wav"
            sf.write(str(wav), audio, SAMPLE_RATE, subtype="PCM_16")
            codec = ["-c:a", "libmp3lame", "-q:a", "2"] if fmt == "mp3" else ["-c:a", "aac", "-b:a", bitrate]
            _ffmpeg(["-i", str(wav), *codec, str(out)])
    print(f"Wrote {out} ({len(audio) / SAMPLE_RATE:.1f}s of audio)")
    return out


# ── Encoding ─────────────────────────────────────────────────────────────────

def _ffmpeg(args: list[str]):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
                            capture_output=True, text=True, creationflags=_NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed:\n{result.stderr.strip()}")


def _ffmeta_escape(value: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def _add_cover(m4a_path: Path, cover: Path | None):
    if not cover:
        return
    from mutagen import mp4
    fmt = mp4.MP4Cover.FORMAT_PNG if cover.suffix.lower() == ".png" else mp4.MP4Cover.FORMAT_JPEG
    audio = mp4.MP4(str(m4a_path))
    audio["covr"] = [mp4.MP4Cover(cover.read_bytes(), imageformat=fmt)]
    audio.save()


def _encode_combined(wavs: list[Path], titles: list[str], book: Book, out_path: Path,
                     bitrate: str, work: Path):
    filelist = work / "filelist.txt"
    quoted = (w.as_posix().replace("'", "'\\''") for w in wavs)
    filelist.write_text("".join(f"file '{q}'\n" for q in quoted), encoding="utf-8")
    meta = [";FFMETADATA1", f"title={_ffmeta_escape(book.title)}",
            f"album={_ffmeta_escape(book.title)}", f"artist={_ffmeta_escape(book.author)}",
            "genre=Audiobook"]
    start = 0
    for wav, title in zip(wavs, titles):
        end = start + round(sf.info(str(wav)).frames * 1000 / SAMPLE_RATE)
        meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}",
                 f"title={_ffmeta_escape(title)}"]
        start = end
    metafile = work / "metadata.txt"
    metafile.write_text("\n".join(meta) + "\n", encoding="utf-8")
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(filelist), "-i", str(metafile),
             "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
             "-c:a", "aac", "-b:a", bitrate, "-f", "mp4", str(out_path)])
    _add_cover(out_path, book.cover)


def _encode_chapter(wav: Path, out_path: Path, book: Book, title: str, track: int, total: int,
                    bitrate: str):
    tags = {"title": title, "album": book.title, "artist": book.author, "track": f"{track}/{total}",
            "genre": "Audiobook"}
    args = ["-i", str(wav), "-c:a", "aac", "-b:a", bitrate]
    for k, v in tags.items():
        args += ["-metadata", f"{k}={v}"]
    _ffmpeg(args + ["-f", "mp4", str(out_path)])
    _add_cover(out_path, book.cover)


# ── Whole book ───────────────────────────────────────────────────────────────

def render_book(book: Book, settings: TtsSettings, out_dir: Path, mode: str = "m4b",
                bitrate: str = "128k", stop_event=None, into_folder: bool = False) -> list[Path]:
    """Render a book to audio. Chapters are cached so a stopped run resumes.

    into_folder: out_dir is the book's own folder (a single chapter file converted on its
    own), so per-chapter .m4a files go straight into it, named after the source file.
    """
    if not book.chapters:
        raise ValueError(f"'{book.name}' has no text to read")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = WORK_ROOT / safe_filename(book.name)
    work.mkdir(parents=True, exist_ok=True)

    speaker = make_speaker(settings)
    n = len(book.chapters)
    print(f"'{book.title}' – {n} chapter(s), voice {settings.voice}"
          + (f" + {settings.blend_voice} {settings.blend_amount:.0%}" if settings.blend_voice else "")
          + f", language {settings.language}, speed {settings.speed}")

    wavs = []
    for i, ch in enumerate(book.chapters, start=1):
        if stop_event is not None and stop_event.is_set():
            raise Stopped()
        key = hashlib.sha1("\n".join([settings.audio_key(), ch.title, *ch.paragraphs])
                           .encode("utf-8")).hexdigest()[:12]
        wav = work / f"{i:03d}_{key}.wav"
        if wav.exists():
            print(f"[{i}/{n}] {ch.title} – already rendered")
        else:
            print(f"[{i}/{n}] {ch.title} ({len(ch.paragraphs)} paragraphs)")
            t = time.time()
            audio = render_chapter(speaker, ch, stop_event)
            tmp = wav.with_suffix(".part.wav")
            sf.write(str(tmp), audio, SAMPLE_RATE, subtype="PCM_16")
            tmp.replace(wav)
            secs = len(audio) / SAMPLE_RATE
            print(f"  {secs / 60:.1f} min of audio in {time.time() - t:.0f}s "
                  f"({secs / max(time.time() - t, 1e-6):.1f}× realtime)")
        wavs.append(wav)

    titles = [c.title for c in book.chapters]
    base = safe_filename(f"{book.name} ({settings.voice})")
    print("Encoding…")
    if mode == "chapters" and into_folder:
        outputs = []
        for i, (wav, title) in enumerate(zip(wavs, titles), start=1):
            name = book.name if n == 1 else f"{book.name} {i:02d} {title}"
            out = out_dir / f"{safe_filename(name, 120)}.m4a"
            track, total = book.track if n == 1 and book.track else (i, n)
            _encode_chapter(wav, out, book, title, track, total, bitrate)
            outputs.append(out)
    elif mode == "chapters":
        folder = out_dir / base
        folder.mkdir(exist_ok=True)
        width = max(2, len(str(n)))
        outputs = []
        for i, (wav, title) in enumerate(zip(wavs, titles), start=1):
            out = folder / f"{i:0{width}d} {safe_filename(title, 80)}.m4a"
            _encode_chapter(wav, out, book, title, i, n, bitrate)
            outputs.append(out)
    else:
        out = out_dir / f"{base}.{'m4b' if mode == 'm4b' else 'm4a'}"
        _encode_combined(wavs, titles, book, out, bitrate, work)
        outputs = [out]

    shutil.rmtree(work, ignore_errors=True)
    for o in outputs:
        print(f"Wrote {o}")
    return outputs
