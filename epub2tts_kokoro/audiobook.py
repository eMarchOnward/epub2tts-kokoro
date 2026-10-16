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

from .epub2tts_kokoro import ONNX_LANGS, chap2text_epub, conditional_sentence_case, get_epub_cover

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
    """Strip markdown/HTML syntax and normalise punctuation for reading aloud."""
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
    return re.sub(r"\s+", " ", text).strip()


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
            title = clean_text(m.group(2)) or default_title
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
    return Book(path.stem, t or path.stem, a or "", chapters, cover)


# ── EPUB extraction ──────────────────────────────────────────────────────────

def epub_info(epub_path: Path) -> tuple[str, str]:
    from ebooklib import epub
    book = epub.read_epub(str(epub_path))
    title = book.get_metadata("DC", "title")
    author = book.get_metadata("DC", "creator")
    return (title[0][0] if title else Path(epub_path).stem,
            author[0][0] if author else "")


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

    toc = book.get_toc() if hasattr(book, "get_toc") else []
    items = {item.get_id(): item for item in book.get_items() if item.get_type() == ebooklib.ITEM_DOCUMENT}
    chapters = []
    for item_id, linear in book.spine:
        item = items.get(item_id)
        if item is None or linear != "yes":
            continue
        ch_title, paragraphs = chap2text_epub(item.get_content(), item_id=item_id, toc=toc)
        paragraphs = [clean_text(p) for p in paragraphs]
        paragraphs = [p for p in paragraphs if p]
        if paragraphs:
            chapters.append((ch_title or f"Part {len(chapters) + 1}", paragraphs))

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
    model_path: str
    voices_path: str
    voice: str = "af_heart"
    blend_voice: str = ""         # second voice to mix in ("" = none)
    blend_amount: float = 0.5     # share of blend_voice, 0..1
    lang: str = ""                # "" = derived from the voice name
    speed: float = 1.0            # kokoro-onnx accepts 0.5..2.0
    sentence_pause: float = 0.25  # seconds, added by kokoro-onnx after . ! ?
    clause_pause: float = 0.1     # seconds, added by kokoro-onnx after , ; :
    trim: bool = True             # trim the model's silence between batches
    paragraph_pause: float = 0.6  # seconds
    chapter_pause: float = 2.0    # seconds
    read_titles: bool = True
    provider: str = ""            # ONNX Runtime execution provider ("" = default)

    @property
    def language(self) -> str:
        return self.lang or ONNX_LANGS.get(self.voice[:1], "en-us")

    def audio_key(self) -> str:
        """Everything that changes the rendered audio, for cache invalidation."""
        d = asdict(self)
        d["model_path"] = Path(self.model_path).name
        del d["voices_path"], d["provider"]
        return json.dumps(d, sort_keys=True)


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


class Speaker:
    def __init__(self, settings: TtsSettings):
        self.s = settings
        self.kokoro = _load_kokoro(settings.model_path, settings.voices_path, settings.provider)
        for v in filter(None, (settings.voice, settings.blend_voice)):
            if v not in self.kokoro.voices:
                raise ValueError(f"Voice '{v}' is not in {settings.voices_path}")
        style = self.kokoro.get_voice_style(settings.voice)
        if settings.blend_voice and settings.blend_amount > 0:
            other = self.kokoro.get_voice_style(settings.blend_voice)
            style = style * (1 - settings.blend_amount) + other * settings.blend_amount
        self.style = style

    def speak(self, text: str) -> np.ndarray:
        from nltk.tokenize import sent_tokenize
        text = " ".join(conditional_sentence_case(s.strip()) for s in sent_tokenize(text))
        try:
            audio, _ = self.kokoro.create(
                text, voice=self.style, speed=self.s.speed, lang=self.s.language,
                trim=self.s.trim, sentence_pause=self.s.sentence_pause,
                clause_pause=self.s.clause_pause)
        except ValueError as e:
            # kokoro-onnx raises this for text with nothing pronounceable
            print(f"  skipped (nothing to say): {text[:60]!r} ({e})")
            return np.zeros(0, dtype=np.float32)
        return audio.astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(max(seconds, 0) * SAMPLE_RATE), dtype=np.float32)


def render_chapter(speaker: Speaker, chapter: Chapter, stop_event=None) -> np.ndarray:
    s = speaker.s
    parts = []
    if s.read_titles and chapter.title:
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


def speak_to_wav(settings: TtsSettings, text: str, out_path: Path) -> Path:
    audio = Speaker(settings).speak(text)
    sf.write(str(out_path), audio, SAMPLE_RATE, subtype="PCM_16")
    return Path(out_path)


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
                bitrate: str = "128k", stop_event=None) -> list[Path]:
    """Render a book to audio. Chapters are cached so a stopped run resumes."""
    if not book.chapters:
        raise ValueError(f"'{book.name}' has no text to read")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = WORK_ROOT / safe_filename(book.name)
    work.mkdir(parents=True, exist_ok=True)

    speaker = Speaker(settings)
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
    if mode == "chapters":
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
